"""Regras que protegem o sistema e ainda não tinham teste: validação da topologia, comparação de versões, limites de
senha e de segredo, DB_INIT=off e o cli.py."""
import copy

import pytest

from tests.test_core import BASE, cfg


def vlans(**changes_by_index):
    v = copy.deepcopy(BASE["vlans"])
    for i, ch in changes_by_index.items():
        v[int(i[1:])].update(ch)
    return v


# ---------- validação estrita (422: nada chega aos drivers) ----------
@pytest.mark.parametrize("over, msg", [
    ({"vlans": vlans(i1={"subnet": "2001:db8::/64", "gateway": "2001:db8::1"})}, "somente IPv4"),
    ({"vlans": vlans(i1={"subnet": "192.168.20.0/25", "gateway": "192.168.20.1"})}, "DHCP suportado apenas em sub-redes /24"),
    ({"vlans": vlans(i1={"subnet": "192.168.20.1/24"})}, "192.168.20.1/24"),  # host bits: rede inválida
    ({"vlans": vlans(i1={"gateway": "192.168.20.255"})}, "gateway 192.168.20.255 inválido"),  # broadcast
    ({"vlans": vlans(i1={"gateway": "10.0.0.1"})}, "gateway 10.0.0.1 inválido"),  # fora da sub-rede
    ({"vlans": vlans(i1={"id": 10})}, "VLAN ID duplicado"),
    ({"ports": BASE["ports"] + [{"number": 2, "role": "disabled"}]}, "número de porta duplicado"),
    ({"ports": BASE["ports"] + [{"number": 6, "role": "access"}]}, "acesso exige access_vlan"),
    ({"ports": BASE["ports"] + [{"number": 6, "role": "trunk", "trunk_vlans": [0]}]}, "fora de 1-4094"),
    ({"ports": BASE["ports"] + [{"number": 6, "role": "access", "access_vlan": 99}]}, "VLAN inexistente: [99]"),
    ({"ports": BASE["ports"] + [{"number": 6, "role": "trunk", "trunk_vlans": [10, 77]}]}, "VLAN inexistente: [77]"),
    ({"ports": BASE["ports"] + [{"number": 49, "role": "disabled"}]}, "48"),
    ({"vlans": []}, "at least 1"),
])
def test_invalid_topology_is_rejected_with_reason(client, over, msg):
    r = client.post("/validate", json=cfg(**over))
    assert r.status_code == 422
    assert msg in str(r.json()["detail"])
    assert client.post("/generate/mikrotik", json=cfg(**over)).status_code == 422


def test_semantic_errors_block_generation(client):
    no_wan = cfg(ports=[p for p in BASE["ports"] if p["role"] != "wan"])
    r = client.post("/validate", json=no_wan).json()
    assert r["ok"] is False and "Nenhuma porta WAN definida." in [i["message"] for i in r["issues"]]
    assert client.post("/generate/vyos", json=no_wan).status_code == 422

    two_mgmt = cfg(vlans=vlans(i1={"is_mgmt": True}))
    r = client.post("/validate", json=two_mgmt).json()
    assert r["ok"] is False and "Mais de uma VLAN marcada como gerência." in [i["message"] for i in r["issues"]]


def test_free_ports_are_reported_as_info(client):
    r = client.post("/validate", json=cfg(ports=BASE["ports"] + [{"number": 7, "role": "disabled"}])).json()
    assert r["ok"] is True
    assert {"level": "info", "message": "Portas livres (ficam fora da bridge): [7]"} in r["issues"]


def test_no_mgmt_vlan_fails_admin_access_criterion(client):
    no_mgmt = cfg(vlans=vlans(i0={"is_mgmt": False}))
    items = {i["id"]: i for i in client.post("/score", params={"vendor": "mikrotik"}, json=no_mgmt).json()["items"]}
    assert items["admin_access_by_source"]["status"] == "falha"


# ---------- comparação de versões ----------
def test_diff_lists_every_kind_of_change(client):
    client.put("/topologies/filial", json=BASE)
    v = [x for x in copy.deepcopy(BASE["vlans"]) if x["id"] != 30]
    v.append({"id": 40, "name": "CAMERAS", "subnet": "192.168.40.0/24", "gateway": "192.168.40.1", "dhcp": False})
    v[1]["dhcp"] = False
    ports = [{"number": 1, "role": "wan"}, {"number": 2, "role": "access", "access_vlan": 10},
             {"number": 3, "role": "access", "access_vlan": 40}, {"number": 5, "role": "trunk", "trunk_vlans": [10, 20]}]
    client.put("/topologies/filial", json=cfg(vlans=v, ports=ports, isolate_vlans=True))
    changes = client.get("/topologies/filial/diff", params={"from": 1, "to": 2}).json()["changes"]
    assert "VLAN 30 (WIFI_VISITANTES) removida" in changes
    assert "VLAN 40 (CAMERAS) adicionada: 192.168.40.0/24, gateway 192.168.40.1" in changes
    assert "VLAN 20: DHCP sim → não" in changes
    assert "Porta 4 removida (era acesso na VLAN 30)" in changes
    assert "Porta 3: acesso na VLAN 20 → acesso na VLAN 40" in changes
    assert "Porta 5: tronco com VLANs 10, 20, 30 → tronco com VLANs 10, 20" in changes
    assert "Isolamento entre VLANs: não → sim" in changes


# ---------- limites de autenticação ----------
def test_password_length_limits(secrets):
    from app.auth import create_user
    from app.db import Session
    with Session() as s:
        with pytest.raises(ValueError, match="128"):
            create_user(s, "longa", "x" * 129, "viewer", mfa=False)  # Argon2 com entrada enorme vira negação de serviço
        with pytest.raises(ValueError):
            create_user(s, "invalido", "senha-de-teste-123", "root", mfa=False)


def test_refuses_to_start_with_short_jwt_secret():
    import os, subprocess, sys
    root = os.path.dirname(os.path.dirname(__file__))
    r = subprocess.run([sys.executable, "-c", "import app.auth"], env=dict(os.environ, JWT_SECRET="curto"), cwd=root, capture_output=True)
    assert r.returncode != 0 and "32 caracteres".encode() in r.stderr


# ---------- DB_INIT=off e cli ----------
def test_db_init_off_skips_schema_creation(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    called = []
    monkeypatch.setattr(main, "init_db", lambda: called.append(1))
    monkeypatch.setenv("DB_INIT", "off")
    with TestClient(main.app):
        pass
    assert called == []
    monkeypatch.setenv("DB_INIT", "on")
    with TestClient(main.app):
        pass
    assert called == [1]


def test_cli_creates_user_and_shows_totp_once(secrets, monkeypatch, capsys):
    from app import cli
    answers = iter(["senha-do-cli-12345", "senha-do-cli-12345"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(answers))
    monkeypatch.setattr(cli.sys, "argv", ["cli", "novo_cli", "operator"])
    cli.main()
    out = capsys.readouterr().out
    assert "otpauth://" in out and "Usuário criado." in out


def test_cli_rejects_mismatched_passwords(secrets, monkeypatch):
    from app import cli
    answers = iter(["senha-do-cli-12345", "outra-coisa-12345"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(answers))
    monkeypatch.setattr(cli.sys, "argv", ["cli", "x_cli", "viewer", "--no-mfa"])
    with pytest.raises(SystemExit, match="não conferem"):
        cli.main()
