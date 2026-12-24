"""Produção com banco endurecido: o app inteiro roda como configrack_app (deploy/db-hardening.sql) e DB_INIT=off.

O teste do SQL (tests/test_db_hardening.py) prova as permissões tabela por tabela. Este script prova o caminho de produção
do LEIA-ME de deploy, de ponta a ponta pelo HTTP:
  1. o dono cria o esquema (init_db, como na primeira subida);
  2. aplica deploy/db-hardening.sql e define a senha do configrack_app (gerada aqui, descartável);
  3. sobe o uvicorn com DATABASE_URL=configrack_app e DB_INIT=off;
  4. cria um admin com MFA, entra com TOTP e usa as rotas que gravam: equipamento, topologia, versão, rodada do
     monitor, auditoria e logout;
  5. confere que o servidor não registrou nenhum "permission denied" e que o configrack_app continua sem apagar a trilha.

Uso:  OWNER_DATABASE_URL=postgresql+psycopg://configrack:SENHA@127.0.0.1:5432/configrack python tools/app_restrito_check.py
Sai com código 1 na primeira verificação que falhar. O log do servidor fica em $RUNNER_TEMP/app-restrito.log.
"""
import http.cookiejar
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SQL = RAIZ / "deploy" / "db-hardening.sql"
LOG = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "app-restrito.log"


def checar(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print(f"ok  {msg}")


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    from cryptography.fernet import Fernet
    import pyotp
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    dono = os.environ["OWNER_DATABASE_URL"]
    base_env = dict(os.environ, JWT_SECRET=secrets.token_urlsafe(48), TOTP_ENC_KEY=Fernet.generate_key().decode(),
                    COOKIE_SECURE="false", MONITOR="off")
    base_env.pop("TEST_DATABASE_URL", None)

    # 1. o dono cria o esquema, como na primeira subida da aplicação
    subprocess.run([sys.executable, "-c", "from app.db import init_db; init_db()"], cwd=RAIZ,
                   env=dict(base_env, DATABASE_URL=dono), check=True)
    print("ok  o dono criou o esquema (init_db)")

    # 2. endurecimento + senha descartável do configrack_app
    senha_app = secrets.token_urlsafe(24)
    eng_dono = create_engine(dono)
    with eng_dono.begin() as c:
        c.exec_driver_sql(SQL.read_text(encoding="utf-8"))
        c.execute(text(f"ALTER ROLE configrack_app PASSWORD '{senha_app}'"))  # valor gerado aqui, sem entrada externa
    print("ok  deploy/db-hardening.sql aplicado")
    url_app = make_url(dono).set(username="configrack_app", password=senha_app).render_as_string(hide_password=False)
    env = dict(base_env, DATABASE_URL=url_app, DB_INIT="off")

    # 3. o app sobe só com o usuário restrito
    porta = porta_livre()
    base = f"http://127.0.0.1:{porta}"
    log = open(LOG, "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(porta)],
                           cwd=RAIZ, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise AssertionError(f"o app não subiu com configrack_app e DB_INIT=off (veja {LOG})")
        print("ok  o app subiu com DATABASE_URL=configrack_app e DB_INIT=off")

        # 4. admin criado pelo mesmo caminho do CLI, já com o usuário restrito
        usuario, senha = "admin-restrito", "Senha-" + secrets.token_urlsafe(12)
        criar = ("from app.db import Session; from app.auth import create_user; import sys; "
                 "print(create_user(Session(), sys.argv[1], sys.argv[2], 'admin', by='ci'))")
        segredo = subprocess.run([sys.executable, "-c", criar, usuario, senha], cwd=RAIZ, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
        print("ok  admin com MFA criado pelo usuário restrito")

        jar = http.cookiejar.CookieJar()
        abrir = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def api(metodo, caminho, corpo=None):
            dados = None if corpo is None else json.dumps(corpo).encode()
            req = urllib.request.Request(base + caminho, data=dados, method=metodo,
                                         headers={"Content-Type": "application/json"} if dados else {})
            try:
                with abrir.open(req, timeout=20) as r:
                    txt = r.read().decode()
                    return r.status, (json.loads(txt) if txt and r.headers.get("content-type", "").startswith("application/json") else txt)
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()[:300]

        st, r = api("POST", "/auth/login", {"username": usuario, "password": senha, "totp": pyotp.TOTP(segredo).now()})
        checar(st == 200, f"login com senha + TOTP grava last_totp_step e o audit_log ({st})")
        st, r = api("POST", "/devices", {"name": "SW-Restrito", "vendor": "mikrotik", "ip": "192.168.77.1",
                                         "kind": "switch", "check_port": 22})
        checar(st == 201, f"cadastrar equipamento ({st} {r if st != 201 else ''})")
        st, r = api("PATCH", "/devices/SW-Restrito", {"maintenance": True})
        checar(st == 200 and r["maintenance"] is True, f"editar equipamento ({st})")
        topo = json.loads((RAIZ / "lab" / "mikrotik-chr" / "topologia-lab.json").read_text(encoding="utf-8"))
        st, r = api("PUT", "/topologies/lab-restrito", topo)
        checar(st in (200, 201), f"salvar topologia e versão ({st} {r if st not in (200, 201) else ''})")
        st, r = api("GET", "/topologies/lab-restrito/versions")
        checar(st == 200 and len(r) >= 1, f"listar versões da topologia ({st})")
        st, r = api("POST", "/monitor/run")
        checar(st == 200, f"rodada do monitor grava estado, métrica e evento ({st} {r if st != 200 else ''})")
        st, r = api("GET", "/monitor/overview?hours=1")
        checar(st == 200 and r["devices"], f"painel lê os eventos ({st})")
        st, r = api("GET", "/audit?limit=50")
        eventos = {e["event"] for e in r} if st == 200 else set()
        checar({"login_ok", "device_created", "monitor_run"} <= eventos, f"auditoria registrou as ações ({sorted(eventos)})")
        st, _ = api("POST", "/auth/logout")
        checar(st in (200, 204), f"logout revoga o token (grava token_version) ({st})")
        st, _ = api("GET", "/auth/me")
        checar(st == 401, f"token antigo deixa de valer depois do logout ({st})")
    finally:
        srv.terminate()
        srv.wait(10)
        log.close()

    # 5. nenhum erro de permissão escondido e a trilha continua protegida contra o próprio app
    texto = LOG.read_text(encoding="utf-8")
    checar("permission denied" not in texto.lower() and "Traceback" not in texto, "servidor sem erro de permissão nem exceção")
    eng_app = create_engine(url_app)
    for stmt in ("DELETE FROM audit_log", "UPDATE audit_log SET detail = 'x'", "TRUNCATE audit_log", "DROP TABLE users"):
        try:
            with eng_app.begin() as c:
                c.execute(text(stmt))
        except Exception as e:  # noqa: BLE001 - qualquer recusa serve; aceitar seria a falha
            checar("permission denied" in str(e) or "must be owner" in str(e), f"configrack_app recusado: {stmt}")
        else:
            raise AssertionError(f"configrack_app conseguiu executar: {stmt}")
    eng_app.dispose()
    print("Produção com banco endurecido aprovada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
