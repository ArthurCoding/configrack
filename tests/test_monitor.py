import asyncio
import socket

import pytest

from app import monitor


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_probe_open_and_closed_port():
    async def go():
        srv = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        async with srv:
            ok, lat = await monitor.probe("127.0.0.1", port)
        assert ok == 3 and lat is not None and lat >= 0
        assert await monitor.probe("127.0.0.1", free_port(), timeout=0.5) == (0, None)
    asyncio.run(go())


@pytest.mark.parametrize("ok,lat,prev,expected", [
    (3, 5.0, None, "online"), (3, 250.0, 0.0, "attention"), (2, 5.0, 0.0, "attention"),
    (0, None, 0.0, "attention"), (0, None, None, "attention"), (0, None, 100.0, "offline")])
def test_classify(ok, lat, prev, expected):
    assert monitor.classify(ok, 3, lat, prev, 200) == expected


@pytest.mark.parametrize("var,bad", [("MONITOR_INTERVAL_SECONDS", "10"), ("MONITOR_INTERVAL_SECONDS", "abc"),
                                     ("MONITOR_INTERVAL_SECONDS", "3601"), ("MONITOR_ATTENTION_MS", "0"),
                                     ("MONITOR_ATTENTION_MS", "10001"), ("MONITOR", "talvez")])
def test_bad_env_fails_loudly(monkeypatch, var, bad):
    monkeypatch.setenv(var, bad)
    fn = {"MONITOR_INTERVAL_SECONDS": monitor.interval_seconds, "MONITOR_ATTENTION_MS": monitor.attention_ms,
          "MONITOR": monitor.enabled}[var]
    with pytest.raises(RuntimeError):
        fn()


def test_env_defaults(monkeypatch):
    for v in ("MONITOR", "MONITOR_INTERVAL_SECONDS", "MONITOR_ATTENTION_MS"):
        monkeypatch.delenv(v, raising=False)
    assert monitor.enabled() is False and monitor.interval_seconds() == 60 and monitor.attention_ms() == 200
    monkeypatch.setenv("MONITOR", "on")
    assert monitor.enabled() is True


def fake(results, delay=0.0, before=None):
    calls = []

    async def p(ip, port, attempts=3, timeout=2.0):
        calls.append(ip)
        if before:
            before()
        if delay:
            await asyncio.sleep(delay)
        return results[ip]
    p.calls = calls
    return p


def add(client, name="R1", ip="192.168.10.1"):
    assert client.post("/devices", json={"name": name, "vendor": "vyos", "ip": ip}).status_code == 201


def status(client, name="R1"):
    return {d["name"]: d for d in client.get("/devices").json()}[name]


def test_round_records_events_only_on_change(client):
    add(client)
    assert asyncio.run(monitor.run_round(fake({"192.168.10.1": (3, 4.0)}))) == {"checked": 1, "changed": 1}
    assert asyncio.run(monitor.run_round(fake({"192.168.10.1": (3, 6.0)}))) == {"checked": 1, "changed": 0}
    ev = client.get("/devices/R1/events").json()
    assert [(e["from_status"], e["to_status"]) for e in ev] == [("unchecked", "online")]
    d = status(client)
    assert d["latency_ms"] == 6.0 and d["loss_percent"] == 0 and d["status"] == "online" and d["status_since"]
    assert {m["source"] for m in client.get("/telemetry/R1").json()} == {"tcp"}


def test_offline_needs_two_rounds_and_maintenance_is_flagged(client):
    add(client)
    client.patch("/devices/R1", json={"maintenance": True})
    down = fake({"192.168.10.1": (0, None)})
    asyncio.run(monitor.run_round(down))
    assert status(client)["status"] == "attention"
    asyncio.run(monitor.run_round(down))
    assert status(client)["status"] == "offline"
    last = client.get("/devices/R1/events").json()[0]
    assert last["to_status"] == "offline" and last["maintenance"] is True and last["detail"] == "0/3 conexões, porta 22"
    assert {m["metric"] for m in client.get("/telemetry/R1").json()} == {"loss_percent"}  # sem latência quando nada respondeu


def test_concurrent_rounds_do_not_duplicate_events(client):
    add(client)
    slow = fake({"192.168.10.1": (3, 4.0)}, delay=0.05)

    async def both():
        await asyncio.gather(monitor.run_round(slow), monitor.run_round(slow))
    asyncio.run(both())
    assert len(client.get("/devices/R1/events").json()) == 1


def test_device_deleted_during_round(client):
    from sqlalchemy import delete
    from app.db import Device, Session
    add(client)

    def drop():
        with Session() as s:
            s.execute(delete(Device))
            s.commit()
    assert asyncio.run(monitor.run_round(fake({"192.168.10.1": (3, 4.0)}, before=drop))) == {"checked": 0, "changed": 0}


def test_endpoint_change_discards_probe_and_resets_status(client):
    add(client)
    p = fake({"192.168.10.1": (0, None)})
    asyncio.run(monitor.run_round(p))
    def edit():
        row = client.patch("/devices/R1", json={"check_port": 2222}).json()
        assert row["status"] == "unchecked" and row["last_check"] is None and row["loss_percent"] is None
    stale = fake({"192.168.10.1": (3, 3)}, before=edit)
    assert asyncio.run(monitor.run_round(stale)) == {"checked": 0, "changed": 0}
    asyncio.run(monitor.run_round(p))
    assert status(client)["status"] == "attention"


def test_alert_after_commit_and_suppress_maintenance(client, monkeypatch):
    notices = []
    monkeypatch.setattr(monitor, "send_notices", notices.extend)
    add(client)
    p = fake({"192.168.10.1": (0, None)})
    for _ in range(3):
        asyncio.run(monitor.run_round(p))
    assert notices == ["R1: attention → offline"]
    client.patch("/devices/R1", json={"maintenance": True})
    asyncio.run(monitor.run_round(fake({"192.168.10.1": (3, 1)})))
    assert len(notices) == 1


def test_snmp_authpriv_snapshot(client, monkeypatch):
    from app import snmp
    from types import SimpleNamespace
    add(client)
    monkeypatch.delenv("SNMP_ENABLED", raising=False)
    assert client.post("/devices/R1/snmp").status_code == 503
    monkeypatch.setenv("SNMP_ENABLED", "on")
    data = {snmp.UPTIME: (0, 250), snmp.CPU: (1, 12), snmp.PORTS["oper_status"]: (9, 1),
            snmp.PORTS["rx_octets"]: (9, 2**60), snmp.PORTS["tx_octets"]: (9, 0)}
    def run(args, **kw):
        assert "authPriv" in args and "-v3" in args and args[-2] == "192.168.10.1"
        index, value = data[args[-1]]
        return SimpleNamespace(stdout=f"{args[-1]}.{index} = {value}\n".encode())
    monkeypatch.setattr(snmp.subprocess, "run", run)
    assert client.post("/devices/R1/snmp").json() == {
        "cpu_percent": 12, "uptime_seconds": 2.5,
        "ports": [{"index": 9, "oper_status": 1, "rx_octets": str(2**60), "tx_octets": "0"}]}


def test_ip_outside_allowed_nets_after_change(client, monkeypatch):
    add(client)
    monkeypatch.setenv("MONITOR_ALLOWED_NETS", "10.0.0.0/8")
    p = fake({})
    asyncio.run(monitor.run_round(p))
    assert p.calls == []  # não conecta
    d = status(client)
    assert d["status"] == "attention"
    assert client.get("/devices/R1/events").json()[0]["detail"] == "IP fora das redes permitidas"


def test_monitor_run_route_permissions_and_audit(anon, secrets, login):
    from sqlalchemy import select
    from app.db import AuditLog, Session
    login(anon, "leitor")
    assert anon.post("/monitor/run").status_code == 403
    assert anon.get("/devices/NAO-EXISTE/events").status_code == 404
    anon.post("/auth/logout")
    login(anon, "operador", secrets["op"])
    assert anon.post("/monitor/run").json() == {"checked": 0, "changed": 0}
    with Session() as s:
        assert any(r.event == "monitor_run" and r.detail == "checked=0 changed=0" for r in s.scalars(select(AuditLog)))


def test_delete_device_removes_its_events(anon, secrets, login):
    login(anon, "operador", secrets["op"])
    add(anon)
    asyncio.run(monitor.run_round(fake({"192.168.10.1": (3, 4.0)})))
    anon.post("/auth/logout")
    login(anon, "admin", secrets["ad"])
    assert anon.delete("/devices/R1").status_code == 204
    add(anon)  # mesmo nome de novo: histórico começa vazio
    assert anon.get("/devices/R1/events").json() == []


def test_loop_survives_errors_and_stops(monkeypatch, caplog):
    monkeypatch.setattr(monitor, "interval_seconds", lambda: 0)
    calls = []

    async def go():
        stop = asyncio.Event()

        async def round_fn():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("banco fora do ar")
            if len(calls) >= 3:
                stop.set()
            return {"checked": 0, "changed": 0}
        await asyncio.wait_for(monitor.loop(stop, round_fn), 5)
    with caplog.at_level("ERROR", logger="configrack.monitor"):
        asyncio.run(go())
    assert len(calls) == 3 and "banco fora do ar" in caplog.text


def test_monitor_off_by_default_does_not_start(client, monkeypatch):
    monkeypatch.delenv("MONITOR", raising=False)
    assert client.get("/devices").status_code == 200 and monitor._task is None


def test_monitor_on_starts_and_stops_with_app(monkeypatch, secrets):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv("MONITOR", "on")
    started = []

    async def fake_loop(stop, round_fn=None):
        started.append(1)
        await stop.wait()
    monkeypatch.setattr(monitor, "loop", fake_loop)
    with TestClient(app):
        assert started == [1] and monitor._task is not None
    assert monitor._task is None
