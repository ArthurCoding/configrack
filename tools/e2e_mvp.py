"""Teste de ponta a ponta do MVP no navegador, do jeito que o auditor usa.

Sobe o app com banco SQLite descartável, cria um operador com MFA e percorre:
login com código TOTP -> importar /export do MikroTik (fictício) -> conferir recomendações -> marcar a gerência ->
salvar versão -> gerar a configuração MikroTik -> ver o score -> baixar a configuração e o relatório do auditor.

Uso:  python tools/e2e_mvp.py [pasta-de-saida]   (padrão: e2e-artefatos/)
Pré-requisitos: requirements.txt + `pip install playwright` + `python -m playwright install --with-deps chromium`.
Sai com código 1 na primeira verificação que falhar; capturas e arquivos baixados ficam na pasta de saída.
"""
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
EXPORT = RAIZ / "tests" / "fixtures" / "mikrotik-export-exemplo.rsc"
SAIDA = Path(sys.argv[1] if len(sys.argv) > 1 else RAIZ / "e2e-artefatos").resolve()
USUARIO, SENHA = "auditor-e2e", "Senha-E2E-" + secrets.token_urlsafe(9)  # descartável, só existe neste banco temporário


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def checar(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print(f"ok  {msg}")


def main() -> int:
    from cryptography.fernet import Fernet
    import pyotp

    SAIDA.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="ncp-e2e-"))
    env = dict(os.environ,
               DATABASE_URL=f"sqlite:///{(tmp / 'e2e.db').as_posix()}",
               JWT_SECRET=secrets.token_urlsafe(48),
               TOTP_ENC_KEY=Fernet.generate_key().decode(),
               COOKIE_SECURE="false")  # http em 127.0.0.1, só no teste
    porta = porta_livre()
    url = f"http://127.0.0.1:{porta}/"
    log = open(SAIDA / "servidor.log", "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(porta)],
                           cwd=RAIZ, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(url, timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise AssertionError("o servidor não respondeu em 30 s (veja servidor.log)")

        # Usuário criado pelo mesmo caminho do CLI, no banco que o servidor usa
        criar = ("from app.db import Session; from app.auth import create_user; import sys; "
                 "db = Session(); print(create_user(db, sys.argv[1], sys.argv[2], 'operator', by='e2e'))")
        segredo = subprocess.run([sys.executable, "-c", criar, USUARIO, SENHA], cwd=RAIZ, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
        totp = pyotp.TOTP(segredo)

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            nav = pw.chromium.launch()
            pagina = nav.new_page(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            erros = []
            pagina.on("pageerror", lambda e: erros.append(str(e)))
            pagina.on("console", lambda m: m.type == "error" and "401" not in m.text and erros.append(m.text))
            foto = lambda nome: pagina.screenshot(path=str(SAIDA / f"{nome}.png"), full_page=True)

            # 1. Login com MFA
            pagina.goto(url)
            pagina.fill("#u", USUARIO)
            pagina.fill("#p", SENHA)
            pagina.fill("#c", totp.now())
            foto("01-login")
            pagina.press("#c", "Enter")
            pagina.wait_for_selector(".tab", timeout=10000)
            checar(pagina.get_by_role("tab", name="Topologia").count() == 1, "login com MFA abre o app")

            # 2. Importar o /export
            pagina.locator("input[type=file][accept*='.rsc']").set_input_files(str(EXPORT))
            pagina.wait_for_selector("text=importada", timeout=10000)
            checar(pagina.get_by_label("Hostname").input_value() == "Loja-Exemplo-Core",
                   "hostname do export vira o hostname da topologia")
            recs = pagina.locator(".recs-warning .rec").all_inner_texts()
            checar(pagina.locator(".recs-warning h3").inner_text().startswith("Recomendações") and len(recs) >= 1,
                   f"recomendações do export aparecem ({len(recs)} itens)")
            foto("02-importado")

            # 3. Marcar a gerência (VLAN 10), pedir isolamento entre VLANs e salvar uma versão
            pagina.get_by_label("Gerência").first.check()
            pagina.get_by_label("Isolar as VLANs entre si", exact=False).check()
            pagina.fill("#tn", "loja-exemplo")
            pagina.get_by_role("button", name="Salvar versão").click()
            pagina.wait_for_selector("text=/Salva: loja-exemplo versão 1/", timeout=10000)
            checar(True, "topologia salva como versão 1")

            # 4. Gerar a configuração MikroTik e conferir o score
            pagina.get_by_role("tab", name="Gerar configuração").click()
            pagina.select_option("#vendor", "mikrotik")
            pagina.wait_for_selector(".score-num", timeout=10000)
            score = pagina.locator(".score-num").inner_text()
            checar(re.fullmatch(r"\d{1,3}", score) is not None and int(score) >= 90,
                   f"score de hardening com isolamento ligado ({score} de 100)")
            pagina.get_by_role("button", name="Gerar", exact=True).click()
            pre = pagina.wait_for_selector("pre", timeout=10000).inner_text()
            checar("/interface bridge" in pre and "vlan-filtering" in pre, "configuração MikroTik gerada com bridge e VLAN filtering")
            checar("192.168.10.0/24" in pre, "acesso administrativo restrito à sub-rede de gerência")
            checar("chain=forward" in pre and "action=drop" in pre, "regras de isolamento entre VLANs no script")
            foto("03-gerado")

            # Comparar com o export de onde a topologia saiu: tem de avisar que aplicar por cima dá conflito
            pagina.locator("input[type=file][accept='.rsc,.txt']").set_input_files(str(EXPORT))
            pagina.wait_for_selector("text=Não aplique este script", timeout=10000)
            checar(pagina.locator(".recs summary", has_text="Conflitos").count() == 1, "comparação com o export aponta os conflitos")
            foto("03b-comparado")

            # 5. Baixar a configuração e o relatório
            with pagina.expect_download() as d:
                pagina.get_by_role("button", name="Baixar", exact=True).click()
            cfg = SAIDA / d.value.suggested_filename
            d.value.save_as(cfg)
            checar(cfg.read_text(encoding="utf-8") == pre, f"arquivo baixado ({cfg.name}) igual ao exibido")
            with pagina.expect_download(timeout=30000) as d:
                pagina.get_by_role("button", name="Baixar relatório do auditor").click()
            rel = SAIDA / d.value.suggested_filename
            d.value.save_as(rel)
            html = rel.read_text(encoding="utf-8")
            checar("<html" in html.lower() and "Loja-Exemplo-Core" in html, f"relatório do auditor baixado ({rel.name})")
            foto("04-final")

            checar(not erros, "nenhum erro de JavaScript no console" + (f": {erros}" if erros else ""))
            nav.close()
        print(f"\nFluxo do MVP aprovado. Artefatos em {SAIDA}")
        return 0
    except Exception as e:  # noqa: BLE001 - o teste reporta qualquer falha e devolve 1
        print(f"FALHOU: {e}")
        return 1
    finally:
        srv.terminate()
        srv.wait(timeout=10)
        log.close()


if __name__ == "__main__":
    sys.exit(main())
