"""Relatório exportável do Auditor de Infraestrutura (POST /report)."""
import copy
import hashlib
import json
import re

from fastapi.testclient import TestClient

from app.drivers import DRIVERS
from app.main import app
from tests.test_core import BASE, cfg


def test_relatorio_e_um_html_para_baixar_com_score_de_todos_os_vendors(client):
    r = client.post("/report", json=BASE)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    disp = r.headers["content-disposition"]
    assert disp.startswith("attachment;") and f'{BASE["hostname"]}-relatorio-auditor.html' in disp
    html = r.text
    assert html.startswith("<!doctype html>") and BASE["hostname"] in html
    for d in DRIVERS.values():
        assert d.META["name"] in html
    # mesmo número que a tela mostra: o relatório usa o mesmo score()
    mk = client.post("/score", params={"vendor": "mikrotik"}, json=BASE).json()["score"]
    assert re.search(rf'data-vendor="mikrotik"[^>]*>\s*{mk}\b', html)
    assert "operador" in html  # quem gerou
    assert "não o equipamento" in html  # limite do relatório declarado


def test_relatorio_traz_impressao_digital_da_topologia(client):
    html = client.post("/report", json=BASE).text
    # mesma serialização usada pelo servidor: JSON canônico do modelo validado
    from app.models import Config
    canon = json.dumps(Config.model_validate(BASE).model_dump(), sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canon.encode()).hexdigest() in html


def test_relatorio_funciona_com_topologia_reprovada_e_lista_os_erros(client):
    v = copy.deepcopy(BASE["vlans"])
    v[1]["gateway"] = "192.168.20.150"
    r = client.post("/report", json=cfg(vlans=v))
    assert r.status_code == 200  # auditar topologia ruim é justamente o caso de uso
    assert "dentro do pool DHCP" in r.text and "Reprovada" in r.text


def test_relatorio_escapa_texto(client):
    # Os campos já são restritos por regex; ainda assim nada vira HTML. Sem <script> nem atributos de evento.
    html = client.post("/report", json=BASE).text
    assert "<script" not in html.lower() and not re.search(r"\son\w+=", html)


def test_relatorio_exige_login_e_aceita_leitor(anon, login):
    assert anon.post("/report", json=BASE).status_code == 401
    c = TestClient(app)
    assert login(c, "leitor").status_code == 200
    assert c.post("/report", json=BASE).status_code == 200


def test_relatorio_vai_para_a_trilha_de_auditoria(client, secrets, login):
    client.post("/report", json=BASE)
    admin = TestClient(app)
    assert login(admin, "admin", secrets["ad"]).status_code == 200
    ev = [e for e in admin.get("/audit").json() if e["event"] == "report"]
    assert ev and ev[0]["username"] == "operador" and BASE["hostname"] in ev[0]["detail"]


def test_relatorio_rejeita_entrada_invalida(client):
    assert client.post("/report", json=cfg(hostname="x;reboot")).status_code == 422
