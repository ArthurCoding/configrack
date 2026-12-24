"""deploy/db-hardening.sql contra PostgreSQL real (no CI). No SQLite não há usuários de banco: o teste é pulado."""
import secrets as pysecrets
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.db import Device, engine

SQL = Path(__file__).resolve().parent.parent / "deploy" / "db-hardening.sql"
pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="só PostgreSQL tem usuários de banco")


def test_app_role_writes_data_but_cannot_touch_audit_or_schema(secrets):
    with engine.begin() as c:
        c.exec_driver_sql(SQL.read_text(encoding="utf-8"))
        c.exec_driver_sql(SQL.read_text(encoding="utf-8"))  # idempotente
        pw = pysecrets.token_urlsafe(24)
        c.execute(text(f"ALTER ROLE configrack_app PASSWORD '{pw}'"))  # valor gerado aqui, sem entrada externa
    app_engine = create_engine(engine.url.set(username="configrack_app", password=pw))
    try:
        with app_engine.begin() as c:  # o uso normal funciona
            c.execute(Device.__table__.insert().values(name="X1", vendor="vyos"))
            c.execute(text("DELETE FROM devices WHERE name = 'X1'"))
            c.execute(text("INSERT INTO device_events (ts, device, from_status, to_status, maintenance, detail) "
                           "VALUES (now(), 'X1', 'unchecked', 'online', false, 't')"))
            c.execute(text("DELETE FROM device_events WHERE device = 'X1'"))
            c.execute(text("INSERT INTO audit_log (ts, event, username, ip, detail) VALUES (now(), 't', 't', '127.0.0.1', 't')"))
            assert c.execute(text("SELECT count(*) FROM users")).scalar() == 3
        for stmt in ["DELETE FROM audit_log", "TRUNCATE audit_log", "UPDATE audit_log SET detail = 'x'", "UPDATE device_events SET detail = 'x'",
                     "DROP TRIGGER audit_log_no_change ON audit_log", "CREATE TABLE intrusa (id int)",
                     "ALTER TABLE users ADD COLUMN x int"]:
            with app_engine.connect() as c, pytest.raises(ProgrammingError, match="permission denied|must be owner"):
                c.execute(text(stmt))
    finally:
        app_engine.dispose()
        with engine.begin() as c:
            c.exec_driver_sql("DROP OWNED BY configrack_app; DROP ROLE configrack_app")
