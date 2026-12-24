import pyotp
from sqlalchemy import select
from test_core import BASE

from app.db import AuditLog, Session

WRONG = "errada-errada-1"


def rows():
    with Session() as s:
        return [(r.event, r.username, r.ip, r.detail) for r in s.scalars(select(AuditLog).order_by(AuditLog.id))]


def test_login_events_recorded_and_no_secret_in_log(anon, secrets, login):
    login(anon, "operador", secrets["op"], password=WRONG)  # senha errada
    login(anon, "naoexiste")
    code = pyotp.TOTP(secrets["op"]).now()
    login(anon, "operador", code=code)
    got = rows()
    assert ("login_fail", "operador", "testclient", "senha_invalida") in got
    assert ("login_fail", "naoexiste", "testclient", "usuario_inexistente") in got
    assert ("login_ok", "operador", "testclient", None) in got
    assert ("user_created", "operador", "cli", "role=operator mfa=True por=cli") in got
    dump = str(got)
    for secret in (WRONG, code, secrets["op"], "senha-de-teste-123"):
        assert secret not in dump  # pilar 3: nada sensível na trilha


def test_totp_failure_and_lockout_are_logged(anon, secrets, login):
    login(anon, "operador")  # senha certa, sem código
    for _ in range(4):
        login(anon, "operador", password=WRONG)
    got = rows()
    assert ("login_fail", "operador", "testclient", "totp_invalido") in got
    assert any(e == "account_locked" and u == "operador" for e, u, _, _ in got)
    login(anon, "operador", secrets["op"])  # conta bloqueada, mesmo com tudo certo
    assert rows()[-1] == ("login_fail", "operador", "testclient", "conta_bloqueada")


def test_generate_and_access_denied_are_logged(anon, secrets, login):
    login(anon, "leitor")
    assert anon.post("/generate/mikrotik", json=BASE).status_code == 403
    assert ("access_denied", "leitor", "testclient", "POST /generate/mikrotik") in rows()
    anon.post("/auth/logout")
    login(anon, "operador", secrets["op"])
    assert anon.post("/generate/mikrotik", json=BASE).status_code == 200
    assert ("generate", "operador", "testclient", "mikrotik host=SW-CORE-01 vlans=3") in rows()


def test_audit_endpoint_is_admin_only(anon, secrets, login):
    login(anon, "operador", secrets["op"])
    assert anon.get("/audit").status_code == 403
    anon.post("/auth/logout")
    login(anon, "admin", secrets["ad"])
    r = anon.get("/audit?limit=5")
    assert r.status_code == 200 and len(r.json()) == 5
    assert r.json()[0]["event"] == "login_ok" and r.json()[0]["username"] == "admin"  # mais recente primeiro
    assert anon.get("/audit?limit=9999").status_code == 422


def test_audit_log_is_append_only_at_db_level(anon, secrets, login):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    login(anon, "operador", secrets["op"], password=WRONG)  # garante ao menos uma linha
    for stmt in ("UPDATE audit_log SET detail = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="somente insercao"):
            with Session() as s:
                s.execute(text(stmt))
                s.commit()
    assert rows()  # nada foi apagado nem alterado


def test_audit_export_to_file_matches_db_and_has_no_secret(anon, secrets, login, tmp_path, monkeypatch):
    import json
    from app import audit as audit_mod
    f = tmp_path / "audit.log"
    monkeypatch.setenv("AUDIT_LOG_FILE", str(f))
    audit_mod.configure_export()
    try:
        login(anon, "operador", secrets["op"], password=WRONG)
        code = pyotp.TOTP(secrets["op"]).now()
        login(anon, "operador", code=code)
    finally:
        monkeypatch.delenv("AUDIT_LOG_FILE")
        audit_mod.configure_export()  # volta a não exportar
    lines = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]
    assert [(l["event"], l["username"], l["detail"]) for l in lines] == [
        ("login_fail", "operador", "senha_invalida"), ("login_ok", "operador", None)]
    assert WRONG not in f.read_text() and code not in f.read_text() and secrets["op"] not in f.read_text()
