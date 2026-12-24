import pytest
from sqlalchemy import select

from app.db import AuditLog, Session


def add(client, name="FW-MATRIZ", vendor="fortinet"):
    return client.post("/devices", json={"name": name, "vendor": vendor})


def test_device_validation_and_duplicates(client):
    assert add(client).status_code == 201
    assert add(client).status_code == 409
    assert add(client, vendor="ciscoxyz").status_code == 422  # vendor sem driver
    assert add(client, name='x"; rm -rf /').status_code == 422  # injeção no nome
    assert client.post("/devices", json={"name": "A1", "vendor": "vyos", "senha": "x"}).status_code == 422  # campo extra
    assert [d["name"] for d in client.get("/devices").json()] == ["FW-MATRIZ"]


def test_collect_stores_simulated_samples_marked_as_such(client):
    add(client); add(client, "RT-FILIAL", "mikrotik")
    assert client.post("/telemetry/collect").json() == {"source": "simulated", "devices": 2}
    latest = client.get("/telemetry/latest").json()
    assert len(latest) == 8 and {m["source"] for m in latest} == {"simulated"}
    assert {m["device"] for m in latest} == {"FW-MATRIZ", "RT-FILIAL"}
    client.post("/telemetry/collect")
    assert len(client.get("/telemetry/latest").json()) == 8  # latest = 1 por equipamento e métrica
    hist = client.get("/telemetry/FW-MATRIZ", params={"metric": "cpu_percent", "limit": 5}).json()
    assert len(hist) == 2 and all(h["metric"] == "cpu_percent" for h in hist)
    with Session() as s:  # coleta fica na trilha, sem valores sensíveis
        assert any(r.event == "telemetry_collect" and r.detail.startswith("source=simulated devices=2 ")
                   for r in s.scalars(select(AuditLog)))


def test_viewer_can_read_but_not_write(anon, secrets, login):
    login(anon, "leitor")
    assert anon.get("/devices").status_code == 200 and anon.get("/telemetry/latest").status_code == 200
    assert anon.post("/devices", json={"name": "X1", "vendor": "vyos"}).status_code == 403
    assert anon.post("/telemetry/collect").status_code == 403


def test_unauthenticated_is_rejected(anon):
    for method, url in [("get", "/devices"), ("get", "/telemetry/latest"), ("post", "/telemetry/collect")]:
        assert getattr(anon, method)(url).status_code == 401


def test_collect_is_rate_limited(client):
    from app.ratelimit import COLLECT_PER_MIN
    for _ in range(COLLECT_PER_MIN):
        assert client.post("/telemetry/collect").status_code == 200
    assert client.post("/telemetry/collect").status_code == 429


def test_unknown_source_fails_loudly(client, monkeypatch):
    from app import telemetry
    monkeypatch.setenv("TELEMETRY_SOURCE", "snmpv3")  # ainda não existe: nunca cair em simulado em silêncio
    with pytest.raises(RuntimeError, match="TELEMETRY_SOURCE inválido"):
        telemetry.source()


def test_collect_purges_samples_older_than_retention(client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.db import Metric
    monkeypatch.setenv("TELEMETRY_RETENTION_DAYS", "30")
    add(client)
    old = datetime.now(timezone.utc) - timedelta(days=31)
    with Session() as s:
        s.add(Metric(ts=old, device="FW-MATRIZ", metric="cpu_percent", value=1.0, source="simulated"))
        s.commit()
    assert client.post("/telemetry/collect").status_code == 200
    with Session() as s:
        assert all(m.ts.replace(tzinfo=timezone.utc) > old for m in s.scalars(select(Metric)))
        assert any(r.event == "telemetry_collect" and "purged=1" in r.detail for r in s.scalars(select(AuditLog)))


def test_invalid_retention_fails_loudly(monkeypatch):
    from app import telemetry
    monkeypatch.setenv("TELEMETRY_RETENTION_DAYS", "0")
    with pytest.raises(RuntimeError, match="TELEMETRY_RETENTION_DAYS"):
        telemetry.retention_days()


FULL = {"name": "CHR-LAB", "vendor": "mikrotik", "ip": "192.168.10.1", "kind": "roteador",
        "model": "CHR 7.23.8", "site": "Fortaleza", "floor": "2", "check_port": 22}


def test_device_inventory_fields_and_defaults(client):
    assert client.post("/devices", json=FULL).status_code == 201
    assert client.post("/devices", json={"name": "SRV-1", "vendor": None, "ip": "10.0.0.5", "kind": "servidor"}).status_code == 201
    d = {x["name"]: x for x in client.get("/devices").json()}
    assert {k: d["CHR-LAB"][k] for k in FULL} == FULL
    assert d["CHR-LAB"]["status"] == "unchecked" and d["CHR-LAB"]["maintenance"] is False
    assert d["SRV-1"]["vendor"] is None and d["SRV-1"]["check_port"] == 22 and d["SRV-1"]["model"] == ""


@pytest.mark.parametrize("over", [{"ip": "8.8.8.8"}, {"ip": "127.0.0.1"}, {"ip": "169.254.1.1"}, {"ip": "::1"},
                                  {"ip": "chr.local"}, {"kind": "geladeira"}, {"check_port": 0}, {"check_port": 65536},
                                  {"model": "x" * 65}, {"floor": "x" * 17}, {"site": "<script>"}])
def test_device_rejects_bad_inventory(client, over):
    assert client.post("/devices", json=FULL | over).status_code == 422


def test_device_without_ip_is_no_ip(client):
    client.post("/devices", json={"name": "SW-2", "vendor": "vyos"})
    assert client.get("/devices").json()[0]["status"] == "no_ip"


def test_patch_and_delete_permissions(anon, secrets, login):
    login(anon, "operador", secrets["op"])
    anon.post("/devices", json=FULL)
    r = anon.patch("/devices/CHR-LAB", json={"maintenance": True, "floor": "3"})
    assert r.status_code == 200 and r.json()["maintenance"] is True and r.json()["floor"] == "3"
    assert anon.patch("/devices/CHR-LAB", json={"name": "OUTRO"}).status_code == 422  # nome não muda
    assert anon.patch("/devices/NAO-EXISTE", json={"floor": "1"}).status_code == 404
    assert anon.delete("/devices/CHR-LAB").status_code == 403  # operador não exclui
    anon.post("/auth/logout")
    login(anon, "admin", secrets["ad"])
    assert anon.delete("/devices/CHR-LAB").status_code == 204 and anon.get("/devices").json() == []
    with Session() as s:
        events = {r.event for r in s.scalars(select(AuditLog))}
    assert {"device_updated", "device_deleted"} <= events


def test_allowed_nets_env(monkeypatch):
    from app import monitor
    monkeypatch.setenv("MONITOR_ALLOWED_NETS", "192.168.10.0/24")
    assert monitor.check_ip("192.168.10.9") == "192.168.10.9"
    with pytest.raises(ValueError):
        monitor.check_ip("192.168.20.9")
    monkeypatch.setenv("MONITOR_ALLOWED_NETS", "isso-nao-e-rede")
    with pytest.raises(RuntimeError):
        monitor.allowed_nets()


def test_old_database_gains_inventory_columns(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session as OrmSession
    from app import db
    from app.telemetry import device_dict
    eng = create_engine(f"sqlite:///{tmp_path / 'velho.db'}")
    with eng.begin() as c:  # esquema de antes do inventário (vendor NOT NULL)
        c.execute(text("CREATE TABLE devices (id INTEGER PRIMARY KEY, name VARCHAR(63) UNIQUE, vendor VARCHAR(16) NOT NULL)"))
        c.execute(text("INSERT INTO devices (name, vendor) VALUES ('ANTIGO', 'vyos')"))
    db.add_new_columns(eng)
    assert {"ip", "kind", "site", "floor", "maintenance", "status"} <= {c["name"] for c in inspect(eng).get_columns("devices")}
    with OrmSession(eng) as s:
        d = device_dict(s.scalar(select(db.Device)))
    assert d["name"] == "ANTIGO" and d["status"] == "no_ip" and d["kind"] == "outro" and d["maintenance"] is False
