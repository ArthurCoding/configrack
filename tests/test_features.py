"""Topologias com histórico, gestão de usuários, troca de senha, revogação de sessão e score de hardening."""
import copy
import os
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import PW
from tests.test_core import BASE, cfg

NEW_PW = "outra-senha-forte-456"
ROOT = os.path.dirname(os.path.dirname(__file__))


def as_admin(secrets, login):
    c = TestClient(app)
    assert login(c, "admin", secrets["ad"]).status_code == 200
    return c


# ---------- topologias ----------
def test_save_versions_and_diff(client):
    r = client.put("/topologies/matriz", json=BASE)
    assert r.json() == {"name": "matriz", "version": 1, "changed": True}
    assert client.put("/topologies/matriz", json=BASE).json()["changed"] is False  # igual: sem versão nova
    v = copy.deepcopy(BASE["vlans"])
    v[1]["gateway"] = "192.168.20.254"
    ports = copy.deepcopy(BASE["ports"]) + [{"number": 6, "role": "disabled"}]
    assert client.put("/topologies/matriz", json=cfg(hostname="SW-CORE-02", vlans=v, ports=ports)).json()["version"] == 2
    assert [x["version"] for x in client.get("/topologies/matriz/versions").json()] == [2, 1]
    assert client.get("/topologies/matriz/versions/1").json()["config"]["hostname"] == "SW-CORE-01"
    assert client.get("/topologies/matriz").json()["config"]["hostname"] == "SW-CORE-02"
    changes = client.get("/topologies/matriz/diff", params={"from": 1, "to": 2}).json()["changes"]
    assert "Hostname: SW-CORE-01 → SW-CORE-02" in changes
    assert "VLAN 20: gateway 192.168.20.1 → 192.168.20.254" in changes
    assert "Porta 6 adicionada: desativada" in changes
    assert [t["name"] for t in client.get("/topologies").json()] == ["matriz"]


def test_topology_input_is_strict_and_roles_apply(client, secrets, login):
    assert client.put("/topologies/x", json=cfg(senha="segredo")).status_code == 422  # campo extra: nada gravado
    assert client.get("/topologies").json() == []
    assert client.put("/topologies/nome com espaco", json=BASE).status_code == 422
    assert client.put("/topologies/-comeca-com-hifen", json=BASE).status_code == 422
    client.put("/topologies/matriz", json=BASE)
    assert client.delete("/topologies/matriz").status_code == 403  # operador não exclui
    viewer = TestClient(app)
    login(viewer, "leitor")
    assert viewer.get("/topologies/matriz").status_code == 200
    assert viewer.put("/topologies/matriz", json=BASE).status_code == 403  # leitor não grava
    admin = as_admin(secrets, login)
    assert admin.delete("/topologies/matriz").status_code == 200
    assert admin.get("/topologies/matriz/versions").status_code == 404
    events = [e["event"] for e in admin.get("/audit").json()]
    assert "topology_saved" in events and "topology_deleted" in events


def test_old_versions_are_pruned(client, monkeypatch):
    from app import topologies
    monkeypatch.setattr(topologies, "MAX_VERSIONS", 2)
    for i in range(4):
        client.put("/topologies/t", json=cfg(hostname=f"H{i}"))
    assert [x["version"] for x in client.get("/topologies/t/versions").json()] == [4, 3]
    assert client.get("/topologies/t/versions/1").status_code == 404


# ---------- sessão e senha ----------
def test_logout_revokes_the_token(client):
    token = client.cookies.get("session")
    client.post("/auth/logout")
    other = TestClient(app)
    other.cookies.set("session", token)  # token copiado antes do logout
    assert other.get("/auth/me").status_code == 401


def test_password_change(client):
    old_token = client.cookies.get("session")
    assert client.post("/auth/password", json={"current": "errada-errada-1", "new": NEW_PW}).status_code == 400
    assert client.post("/auth/password", json={"current": PW, "new": "curta"}).status_code == 422
    assert client.post("/auth/password", json={"current": PW, "new": PW}).status_code == 422
    assert client.post("/auth/password", json={"current": PW, "new": NEW_PW}).status_code == 200
    assert client.get("/auth/me").status_code == 200  # esta sessão recebeu token novo
    stale = TestClient(app)
    stale.cookies.set("session", old_token)
    assert stale.get("/auth/me").status_code == 401  # o token antigo morreu
    with TestClient(app) as c:  # senha antiga não entra mais
        assert c.post("/auth/login", json={"username": "operador", "password": PW, "totp": "000000"}).status_code == 401


# ---------- usuários ----------
def test_admin_manages_users(secrets, login):
    admin = as_admin(secrets, login)
    r = admin.post("/users", json={"username": "novo_op", "password": NEW_PW, "role": "operator"})
    assert r.status_code == 201 and r.json()["totp_uri"].startswith("otpauth://")
    assert admin.post("/users", json={"username": "novo_op", "password": NEW_PW, "role": "operator"}).status_code == 409
    assert admin.post("/users", json={"username": "x_op", "password": "curta", "role": "operator"}).status_code == 422
    assert admin.post("/users", json={"username": "y_op", "password": NEW_PW, "role": "operator", "mfa": False}).status_code == 422
    listed = {u["username"]: u for u in admin.get("/users").json()}
    assert listed["novo_op"]["mfa"] is True and "totp_secret" not in listed["novo_op"]

    novo = TestClient(app)
    assert login(novo, "novo_op", r.json()["totp_secret"], password=NEW_PW).status_code == 200
    assert admin.patch("/users/novo_op", json={"active": False}).json()["active"] is False
    assert novo.get("/auth/me").status_code == 401  # desativar derruba a sessão aberta
    assert login(TestClient(app), "novo_op", r.json()["totp_secret"], password=NEW_PW).status_code == 401

    assert admin.patch("/users/leitor", json={"role": "operator"}).status_code == 422  # sem MFA não sobe de perfil
    assert admin.patch("/users/operador", json={"role": "viewer"}).json()["role"] == "viewer"
    assert admin.patch("/users/admin", json={"active": False}).status_code == 422  # não se desativa
    assert admin.patch("/users/admin", json={"role": "viewer"}).status_code == 422  # não se rebaixa
    assert admin.patch("/users/fantasma", json={"active": False}).status_code == 404
    assert admin.post("/users", json={"username": "z", "password": NEW_PW, "role": "root"}).status_code == 422


def test_unlock_and_only_admin_manages_users(client, secrets, login):
    assert client.get("/users").status_code == 403  # operador
    anon = TestClient(app)
    for _ in range(5):
        login(anon, "leitor", password="errada-errada-1")
    assert login(anon, "leitor").status_code == 401  # bloqueado
    admin = as_admin(secrets, login)
    assert {u["username"]: u["locked"] for u in admin.get("/users").json()}["leitor"] is True
    admin.patch("/users/leitor", json={"unlock": True})
    assert login(anon, "leitor").status_code == 200


# ---------- score ----------
def test_score_report(client):
    r = client.post("/score", json=BASE).json()
    by = {i["id"]: i for i in r["items"]}
    assert by["inter_vlan_isolation"]["status"] == "falha"  # topologia não pede isolamento
    assert by["admin_access_by_source"]["status"] == "nao_avaliado"  # sem vendor
    assert r["evaluated"] == 75 and r["score"] == round(100 * 55 / 75)
    mk = client.post("/score", params={"vendor": "mikrotik"}, json=BASE).json()
    vy = client.post("/score", params={"vendor": "vyos"}, json=BASE).json()
    assert mk["evaluated"] == 90 and mk["score"] == round(100 * 70 / 90)
    assert {i["id"]: i["status"] for i in vy["items"]}["admin_access_by_source"] == "falha" and vy["score"] < mk["score"]
    assert client.post("/score", params={"vendor": "ciscoxyz"}, json=BASE).status_code == 404


def test_score_counts_isolation_only_where_the_driver_generates_it(client):
    iso = cfg(isolate_vlans=True)
    st = lambda vendor: {i["id"]: i for i in client.post("/score", params={"vendor": vendor} if vendor else {}, json=iso).json()["items"]}["inter_vlan_isolation"]
    assert st(None)["status"] == "nao_avaliado"  # depende do vendor
    assert st("mikrotik")["status"] == "ok" and st("vyos")["status"] == "ok" and st("fortinet")["status"] == "ok"
    for vendor in ("paloalto", "sophos"):
        assert st(vendor)["status"] == "falha" and "não gera" in st(vendor)["reason"]
    assert client.post("/score", params={"vendor": "mikrotik"}, json=iso).json()["score"] == 100


def test_score_drops_on_bad_topology(client):
    v = copy.deepcopy(BASE["vlans"])
    for x in v:
        x["is_mgmt"] = False
    v[1]["gateway"] = "192.168.20.150"
    ports = copy.deepcopy(BASE["ports"]) + [{"number": 6, "role": "wan"}]
    r = client.post("/score", json=cfg(vlans=v, ports=ports)).json()
    failed = {i["id"] for i in r["items"] if i["status"] == "falha"}
    assert failed == {"mgmt_vlan", "gateway_out_of_pool", "single_wan", "inter_vlan_isolation"}
    assert r["score"] == round(100 * 20 / 75)


def test_old_database_gets_new_columns(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(32) UNIQUE, password_hash VARCHAR, role VARCHAR(16),"
                " totp_secret VARCHAR, last_totp_step INTEGER, failed_attempts INTEGER, locked_until INTEGER)")
    con.execute("INSERT INTO users VALUES (1, 'velho', 'x', 'viewer', NULL, 0, 0, 0)")
    con.commit()
    con.close()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db.as_posix()}")
    r = subprocess.run([sys.executable, "-c", "from app.db import init_db; init_db(); init_db()"], env=env, cwd=ROOT, capture_output=True)
    assert r.returncode == 0, r.stderr
    con = sqlite3.connect(db)
    assert con.execute("SELECT token_version, active FROM users").fetchone() == (0, 1)
    con.close()
