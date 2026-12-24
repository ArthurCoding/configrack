from datetime import datetime, timedelta, timezone

from app.db import DeviceEvent, Session
from app.monitor import timeline

T0 = datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)
H = timedelta(hours=1)


def test_timeline_without_events_uses_current_state():
    r = timeline([], "online", T0, T0 + 24 * H)
    assert r["availability"] == 100 and r["downtime_seconds"] == 0
    assert [s["status"] for s in r["segments"]] == ["online"]


def test_timeline_counts_offline_and_ignores_unknown_time():
    events = [(T0 + 2 * H, "unchecked", "online", False), (T0 + 10 * H, "online", "offline", False), (T0 + 16 * H, "offline", "online", False)]
    r = timeline(events, "online", T0, T0 + 24 * H)
    # 2 h não verificado ficam fora; 16 h no ar e 6 h fora do ar
    assert [s["status"] for s in r["segments"]] == ["unchecked", "online", "offline", "online"]
    assert r["downtime_seconds"] == 6 * 3600
    assert r["availability"] == round(100 * 16 / 22, 2)


def test_timeline_attention_counts_as_up_and_unknown_only_is_none():
    r = timeline([(T0 + H, "online", "attention", False)], "attention", T0, T0 + 2 * H)
    assert r["availability"] == 100
    assert timeline([], "no_ip", T0, T0 + H)["availability"] is None  # sem medição não vira 100%


def test_timeline_accepts_naive_utc_from_sqlite():
    naive = (T0 + H).replace(tzinfo=None)
    r = timeline([(naive, "online", "offline", False)], "offline", T0, T0 + 2 * H)
    assert r["availability"] == 50


def test_timeline_planned_downtime_in_maintenance_is_not_counted():
    events = [(T0 + 4 * H, "online", "offline", True), (T0 + 6 * H, "offline", "online", True), (T0 + 7 * H, "online", "online", False)]
    r = timeline(events, "online", T0, T0 + 8 * H)
    assert r["downtime_seconds"] == 0 and r["availability"] == 100
    assert [s["maintenance"] for s in r["segments"]] == [False, True, True, False]
    assert timeline([], "offline", T0, T0 + H, current_maint=True)["availability"] is None


def test_overview_endpoint(client):
    client.post("/devices", json={"name": "SW-01", "vendor": "mikrotik", "ip": "192.168.10.2", "site": "Matriz", "floor": "1"})
    client.post("/devices", json={"name": "AP-02", "vendor": None, "site": "Filial", "floor": "T"})
    now = datetime.now(timezone.utc)
    with Session() as s:
        s.add_all([DeviceEvent(ts=now - 3 * H, device="SW-01", from_status="online", to_status="offline", detail="t"),
                   DeviceEvent(ts=now - 1 * H, device="SW-01", from_status="offline", to_status="online", detail="t"),
                   DeviceEvent(ts=now - 48 * H, device="SW-01", from_status="unchecked", to_status="online", detail="fora")])
        s.commit()
    r = client.get("/monitor/overview", params={"hours": 24})
    assert r.status_code == 200
    d = {x["name"]: x for x in r.json()["devices"]}
    assert [x["name"] for x in r.json()["devices"]] == ["AP-02", "SW-01"]  # ordem por sede, piso, nome
    sw = d["SW-01"]
    assert [s["status"] for s in sw["segments"]] == ["online", "offline", "online"]
    assert 7100 <= sw["downtime_seconds"] <= 7300 and 91 < sw["availability"] < 92
    assert d["AP-02"]["status"] == "no_ip" and d["AP-02"]["availability"] is None
    assert client.get("/monitor/overview", params={"hours": 0}).status_code == 422
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/monitor/overview").status_code == 401


def test_ligar_e_desligar_manutencao_grava_a_fronteira_na_hora(client):
    """CodeRabbit Verify (PR #14): a manutenção só começava/acabava na próxima troca de estado."""
    client.post("/devices", json={"name": "SW-M2", "vendor": "mikrotik", "ip": "192.168.10.9"})
    assert client.patch("/devices/SW-M2", json={"maintenance": True}).status_code == 200
    assert client.patch("/devices/SW-M2", json={"maintenance": True}).status_code == 200  # sem mudança, sem evento
    assert client.patch("/devices/SW-M2", json={"floor": "2"}).status_code == 200  # outro campo, sem evento
    assert client.patch("/devices/SW-M2", json={"maintenance": False}).status_code == 200
    ev = client.get("/devices/SW-M2/events").json()
    assert [(e["from_status"], e["to_status"], e["maintenance"], e["detail"]) for e in ev] == [
        ("unchecked", "unchecked", False, "manutenção desligada"),
        ("unchecked", "unchecked", True, "manutenção ligada"),
    ]


def test_timeline_usa_a_hora_em_que_a_manutencao_foi_ligada_e_desligada():
    # 0-1h online; 1h liga manutenção; 2h cai; 3h volta; 4h desliga manutenção; 4-6h online.
    events = [(T0 + H, "online", "online", True), (T0 + 2 * H, "online", "offline", True),
              (T0 + 3 * H, "offline", "online", True), (T0 + 4 * H, "online", "online", False)]
    r = timeline(events, "online", T0, T0 + 6 * H)
    assert r["downtime_seconds"] == 0 and r["availability"] == 100
    assert [s["maintenance"] for s in r["segments"]] == [False, True, True, True, False]
    # o tempo no ar depois de desligar a manutenção conta (3 h medidas: 0-1h e 4-6h)
    up_contado = sum((datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).total_seconds()
                     for s in r["segments"] if not s["maintenance"])
    assert up_contado == 3 * 3600


def test_manutencao_logo_apos_primeira_falha_nao_vira_100_por_cento():
    """CodeRabbit (PR #14): o evento só de manutenção não pode apagar que o estado veio de "não verificado"."""
    events = [(T0 + H, "unchecked", "attention", False),   # primeira verificação falhou
              (T0 + 2 * H, "attention", "attention", True),  # liga manutenção
              (T0 + 3 * H, "attention", "attention", False)]  # desliga manutenção, ainda sem resposta
    r = timeline(events, "attention", T0, T0 + 5 * H)
    assert r["availability"] is None and r["downtime_seconds"] == 0
