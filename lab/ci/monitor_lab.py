"""Monitoramento real contra o MikroTik CHR do laboratório (M1 a M6 da issue #13).

Roda no runner depois dos testes de isolamento (chr_lab.sh). O runner ganha o IP 192.168.10.60 na bridge da VLAN 10
(gerência), sobe o ConfigRack com banco SQLite descartável e cadastra o CHR (192.168.10.1, porta 22). Depois desliga e
religa a VM de verdade (mata o QEMU e sobe de novo com o mesmo disco) e confere o que o app mostra:

  M1  CHR cadastrado fica online na rodada seguinte
  M2  VM desligada: atenção na 1ª rodada, offline na 2ª (anti-oscilação)
  M3  Painel "Última hora": cartão "fora do ar agora" = 1 em alerta, bloco do CHR offline, trecho offline na linha do tempo
  M4  VM religada: volta online e a disponibilidade fica proporcional (entre 0 e 100%, com tempo fora do ar contado)
  M5  Em manutenção, desligar e religar não muda o tempo fora do ar nem a disponibilidade da conta
  M6  "Tela cheia" ocupa a tela e o painel se atualiza sozinho (a cada 30 s)

Uso (pelo chr_lab.sh):  python3 lab/ci/monitor_lab.py <pasta-de-saida> <script-que-liga-o-chr> <arquivo-pid-do-qemu>
"""
import http.cookiejar
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
OUT, LIGA, PIDFILE = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
CHR, PORTA_CHR, NOME = os.environ.get("LAB_CHR_IP", "192.168.10.1"), int(os.environ.get("LAB_CHR_PORTA", "22")), "CHR-Lab"
falhas = []


def resumo(linha):
    print(linha, flush=True)
    with open(OUT / "resumo.md", "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def checar(cond, msg):
    resumo(("✅ " if cond else "❌ ") + msg)
    if not cond:
        falhas.append(msg)
    return cond


def porta_aberta(ip, porta, timeout=2.0):
    try:
        with socket.create_connection((ip, porta), timeout):
            return True
    except OSError:
        return False


def disponibilidade_esperada(eventos, inicio, fim):
    """Conta independente da do app: no ar = online/atenção, fora = offline; trechos em manutenção, não verificados e a
    atenção logo depois de "não verificado" ficam fora. Usa só os eventos e a janela que o painel devolveu."""
    from datetime import datetime, timezone

    def ts(x):  # SQLite devolve sem fuso (gravado em UTC); PostgreSQL devolve com fuso
        t = datetime.fromisoformat(x)
        return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t
    ini, fim = ts(inicio), ts(fim)
    evs = sorted(eventos, key=lambda e: e["ts"])
    estado, manut, anterior, cursor, up, down = evs[0]["from_status"], False, None, ini, 0.0, 0.0

    def conta(a, b):
        nonlocal up, down
        dur = (b - a).total_seconds()
        if dur <= 0 or manut or (estado == "attention" and anterior in ("unchecked", "no_ip")):
            return
        if estado in ("online", "attention"):
            up += dur
        elif estado == "offline":
            down += dur

    for e in evs:
        t = min(max(ts(e["ts"]), ini), fim)
        conta(cursor, t)
        if e["to_status"] != estado:
            anterior = estado
        estado, manut, cursor = e["to_status"], bool(e["maintenance"]), t
    conta(cursor, fim)
    return round(100 * up / (up + down), 2) if up + down else None


def desliga():
    pid = int(PIDFILE.read_text().strip())
    os.kill(pid, 15)
    for _ in range(60):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.5)
    time.sleep(2)
    print(f"   VM desligada (QEMU {pid} encerrado)", flush=True)


def liga():
    subprocess.run(["bash", LIGA], check=True)
    inicio = time.time()
    while time.time() - inicio < 300:
        if porta_aberta(CHR, PORTA_CHR):
            print(f"   VM religada: porta 22 respondeu em {int(time.time() - inicio)} s", flush=True)
            time.sleep(3)
            return True
        time.sleep(3)
    return False


def main() -> int:
    from cryptography.fernet import Fernet
    import pyotp

    tmp = Path(tempfile.mkdtemp(prefix="ncp-monitor-"))
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{(tmp / 'monitor.db').as_posix()}",
               JWT_SECRET=secrets.token_urlsafe(48), TOTP_ENC_KEY=Fernet.generate_key().decode(),
               COOKIE_SECURE="false", MONITOR="off",
               MONITOR_ATTENTION_MS="1000")  # VM no runner: folga para latência; o teste é de estado, não de desempenho
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    base = f"http://127.0.0.1:{porta}"
    log = open(OUT / "monitor-servidor.log", "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(porta)],
                           cwd=RAIZ, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        usuario, senha = "monitor-lab", "Senha-" + secrets.token_urlsafe(12)
        criar = ("from app.db import Session; from app.auth import create_user; import sys; "
                 "print(create_user(Session(), sys.argv[1], sys.argv[2], 'admin', by='lab'))")
        segredo = subprocess.run([sys.executable, "-c", criar, usuario, senha], cwd=RAIZ, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
        jar = http.cookiejar.CookieJar()
        abrir = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def api(metodo, caminho, corpo=None):
            dados = None if corpo is None else json.dumps(corpo).encode()
            req = urllib.request.Request(base + caminho, data=dados, method=metodo,
                                         headers={"Content-Type": "application/json"} if dados else {})
            try:
                with abrir.open(req, timeout=30) as r:
                    return r.status, json.loads(r.read().decode() or "null")
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()[:300]

        st, _ = api("POST", "/auth/login", {"username": usuario, "password": senha, "totp": pyotp.TOTP(segredo).now()})
        if st != 200:
            raise AssertionError(f"login no app do laboratório falhou ({st})")
        ultima = [0.0]

        def rodada():
            espera = 12 - (time.time() - ultima[0])  # o app limita a 6 rodadas manuais por minuto
            if espera > 0:
                time.sleep(espera)
            ultima[0] = time.time()
            st, r = api("POST", "/monitor/run")
            if st != 200:
                raise AssertionError(f"/monitor/run respondeu {st}: {r}")
            st, devs = api("GET", "/devices")
            d = next(x for x in devs if x["name"] == NOME)
            print(f"   rodada: {d['status']} ({d['loss_percent']}% perda, {d['latency_ms']} ms)", flush=True)
            return d["status"]

        def painel():
            """Painel + disponibilidade esperada calculada de forma independente com os eventos e a mesma janela."""
            st, r = api("GET", "/monitor/overview?hours=1")
            d = next(x for x in r["devices"] if x["name"] == NOME)
            st, evs = api("GET", f"/devices/{NOME}/events?limit=200")
            d["esperada"] = disponibilidade_esperada(evs, r["start"], r["end"])
            return d

        st, r = api("POST", "/devices", {"name": NOME, "vendor": "mikrotik", "ip": CHR, "kind": "roteador",
                                         "check_port": PORTA_CHR, "site": "Laboratorio", "floor": "1"})
        if st != 201:
            raise AssertionError(f"cadastro do CHR falhou ({st}: {r})")

        # M1
        checar(rodada() == "online", "M1 CHR cadastrado (192.168.10.1:22) fica online na rodada seguinte")

        # M2
        desliga()
        s1, s2 = rodada(), rodada()
        checar((s1, s2) == ("attention", "offline"), f"M2 VM desligada: atenção na 1ª rodada, offline na 2ª ({s1} → {s2})")

        # M3 e M6 com o navegador, enquanto o CHR está fora do ar
        from playwright.sync_api import sync_playwright
        sessao = next(c.value for c in jar if c.name == "session")
        with sync_playwright() as pw:
            nav = pw.chromium.launch()
            ctx = nav.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{"name": "session", "value": sessao, "url": base}])
            pg = ctx.new_page()
            cargas = []
            pg.on("request", lambda req: "/monitor/overview" in req.url and cargas.append(time.time()))
            pg.goto(base + "/")
            pg.get_by_role("tab", name="Painel").click()
            pg.wait_for_selector(".resumo")
            pg.get_by_label("Período", exact=True).select_option("1")
            pg.wait_for_selector(".resumo.alerta", timeout=10000)
            fora = pg.locator(".resumo.alerta .resumo-fora").inner_text().strip()
            blocos = pg.locator(".dev.dev-offline").count()
            trechos = pg.locator("svg.tl rect.tl-offline").count()
            pg.screenshot(path=str(OUT / "m3-painel-ultima-hora.png"), full_page=True)
            checar(fora == "1" and blocos == 1 and trechos >= 1,
                   f"M3 Painel 'Última hora': {fora} fora do ar em alerta, linha do CHR offline ({blocos}), trecho offline na linha do tempo ({trechos})")

            pg.get_by_role("button", name="Tela cheia").click()
            pg.wait_for_timeout(1500)
            cheia = pg.evaluate("() => { const e = document.fullscreenElement; if (!e) return null;"
                                " const r = e.getBoundingClientRect(); return [e.className, Math.round(r.width), Math.round(r.height), innerWidth, innerHeight]; }")
            antes = len(cargas)
            pg.wait_for_timeout(65000)
            novas = len(cargas) - antes
            pg.screenshot(path=str(OUT / "m6-painel-tela-cheia.png"))
            checar(bool(cheia) and "painel" in cheia[0] and cheia[1] == cheia[3] and cheia[2] == cheia[4] and novas >= 2,
                   f"M6 Tela cheia ocupa a tela ({cheia}) e o painel se atualizou sozinho {novas}x em 65 s")
            nav.close()

        # M4
        voltou = liga()
        s4 = rodada() if voltou else "sem resposta"
        p4 = painel()
        checar(s4 == "online" and p4["availability"] is not None and 0 < p4["availability"] < 100 and p4["downtime_seconds"] > 0
               and p4["esperada"] is not None and abs(p4["availability"] - p4["esperada"]) <= 0.05,
               f"M4 VM religada volta online ({s4}); disponibilidade {p4['availability']}% (conta independente: {p4['esperada']}%) "
               f"com {p4['downtime_seconds']} s fora do ar")

        # M5
        api("PATCH", f"/devices/{NOME}", {"maintenance": True})
        desliga()
        m1, m2 = rodada(), rodada()
        voltou = liga()
        m3 = rodada() if voltou else "sem resposta"
        api("PATCH", f"/devices/{NOME}", {"maintenance": False})
        p5 = painel()
        st, eventos = api("GET", f"/devices/{NOME}/events?limit=10")
        em_manut = [e for e in eventos if e["maintenance"]]
        checar((m1, m2, m3) == ("attention", "offline", "online") and abs(p5["downtime_seconds"] - p4["downtime_seconds"]) <= 1
               and len(em_manut) >= 3 and p5["esperada"] is not None and abs(p5["availability"] - p5["esperada"]) <= 0.05,
               f"M5 Em manutenção ({m1} → {m2} → {m3}): tempo fora do ar continua {p5['downtime_seconds']} s "
               f"(antes {p4['downtime_seconds']} s), disponibilidade {p5['availability']}% (conta independente: {p5['esperada']}%), "
               f"{len(em_manut)} eventos marcados como manutenção")
        (OUT / "monitor-eventos.json").write_text(json.dumps(eventos, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - qualquer quebra do roteiro reprova o laboratório, com o motivo no resumo
        checar(False, f"monitoramento interrompido: {e}")
    finally:
        srv.terminate()
        srv.wait(10)
        log.close()
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
