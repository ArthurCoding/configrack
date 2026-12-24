"""Um teste por achado da auditoria de 07/12/2026 (relatório de QA de 03/12 + achados novos)."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import telemetry, topologies
from app.db import AuditLog, DeviceEvent, Metric, Session
from app.main import app
from app.monitor import timeline

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
H = timedelta(hours=1)


# N1: equipamento que nunca respondeu não aparece com 100%
def test_primeira_verificacao_falhou_nao_conta_como_no_ar():
    r = timeline([(T0 + H, "unchecked", "attention", False)], "attention", T0, T0 + 3 * H)
    assert r["availability"] is None and r["downtime_seconds"] == 0


def test_atencao_depois_de_online_continua_no_ar():
    r = timeline([(T0 + H, "online", "attention", False)], "attention", T0, T0 + 2 * H)
    assert r["availability"] == 100


# BUG-006: manutenção que já estava ativa antes da janela
def test_manutencao_ativa_no_inicio_da_janela_sai_da_conta():
    eventos = [(T0 + 2 * H, "offline", "online", False)]
    sem = timeline(eventos, "online", T0, T0 + 4 * H)
    com = timeline(eventos, "online", T0, T0 + 4 * H, start_maint=True)
    assert sem["downtime_seconds"] == 2 * 3600 and sem["availability"] == 50
    assert com["downtime_seconds"] == 0 and com["availability"] == 100


def test_overview_le_a_manutencao_do_ultimo_evento_antes_da_janela(client):
    client.post("/devices", json={"name": "SW-M", "vendor": "mikrotik", "ip": "192.168.10.9"})
    agora = datetime.now(timezone.utc)
    with Session() as s:
        s.add_all([DeviceEvent(ts=agora - 30 * H, device="SW-M", from_status="online", to_status="offline", maintenance=True, detail="t"),
                   DeviceEvent(ts=agora - 2 * H, device="SW-M", from_status="offline", to_status="online", maintenance=False, detail="t")])
        s.commit()
    sw = next(d for d in client.get("/monitor/overview", params={"hours": 24}).json()["devices"] if d["name"] == "SW-M")
    assert sw["downtime_seconds"] == 0 and sw["availability"] == 100


# BUG-009: excluir equipamento apaga as métricas
def test_excluir_equipamento_apaga_metricas(anon, secrets, login):
    login(anon, "admin", secrets["ad"])
    anon.post("/devices", json={"name": "RT-X", "vendor": "mikrotik"})
    anon.post("/telemetry/collect")
    with Session() as s:
        assert s.scalar(select(Metric).where(Metric.device == "RT-X")) is not None
    assert anon.delete("/devices/RT-X").status_code == 204
    with Session() as s:
        assert s.scalar(select(Metric).where(Metric.device == "RT-X")) is None


# BUG-005: salvar ao mesmo tempo um nome novo devolve 409, não 500
def test_salvamento_concorrente_responde_409(client, monkeypatch):
    from test_core import BASE
    assert client.put("/topologies/lab", json=BASE).status_code == 200
    monkeypatch.setattr(topologies, "_current", lambda db, name: None)  # como se a outra gravação ainda não aparecesse
    outra = {**BASE, "hostname": "OUTRO"}
    r = client.put("/topologies/lab", json=outra)
    assert r.status_code == 409 and "outra pessoa" in r.json()["detail"]


# BUG-002: SNMP desligado responde antes de tudo; leituras simultâneas limitadas
def test_snmp_desligado_nao_registra_leitura(client, monkeypatch):
    monkeypatch.delenv("SNMP_ENABLED", raising=False)
    client.post("/devices", json={"name": "RT-S", "vendor": "mikrotik", "ip": "192.168.10.7"})
    assert client.post("/devices/RT-S/snmp").status_code == 503
    with Session() as s:
        assert not s.scalar(select(AuditLog).where(AuditLog.event == "snmp_read"))


def test_snmp_ocupado_responde_429(client, monkeypatch):
    monkeypatch.setenv("SNMP_ENABLED", "on")
    client.post("/devices", json={"name": "RT-S", "vendor": "mikrotik", "ip": "192.168.10.7"})
    assert telemetry.SNMP_PARALLEL.acquire(blocking=False) and telemetry.SNMP_PARALLEL.acquire(blocking=False)
    try:
        assert client.post("/devices/RT-S/snmp").status_code == 429
    finally:
        telemetry.SNMP_PARALLEL.release()
        telemetry.SNMP_PARALLEL.release()


# BUG-008: PFSENSE_SOURCES inválido vira mensagem clara, não 500
def test_soc_com_configuracao_invalida_responde_503(client, monkeypatch):
    monkeypatch.setenv("PFSENSE_SOURCES", "nao-e-ip=igb0")
    r = client.get("/soc/events")
    assert r.status_code == 503 and "inválida" in r.json()["detail"]


def test_rota_sem_login_continua_401():
    assert TestClient(app).get("/soc/events").status_code == 401


# BUG-003: corpo em chunked (sem Content-Length) também é medido
def test_corpo_chunked_acima_do_limite_responde_413(client):
    from app.main import MAX_BODY

    def pedacos():
        for _ in range(MAX_BODY // 8192 + 2):
            yield b" " * 8192

    r = client.post("/validate", content=pedacos(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_corpo_chunked_pequeno_continua_funcionando(client):
    from test_core import BASE
    import json
    corpo = json.dumps(BASE).encode()
    r = client.post("/validate", content=iter([corpo[:100], corpo[100:]]), headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["ok"] is True


# Revisão de 14/12 (commit 6c41893): release_db liberava a vaga duas vezes e o SNMP travava o servidor inteiro
def test_leitura_snmp_nao_aumenta_vagas_do_banco_nem_roda_no_loop(client, monkeypatch):
    import threading
    from app import auth, snmp
    monkeypatch.setenv("SNMP_ENABLED", "on")
    client.post("/devices", json={"name": "RT-S", "vendor": "mikrotik", "ip": "192.168.10.7"})
    client.get("/devices")  # garante as vagas criadas
    antes = auth._slots.value
    onde = {}
    monkeypatch.setattr(snmp, "snapshot", lambda ip: onde.setdefault("thread", threading.current_thread().name) and {"ok": True})
    r = client.post("/devices/RT-S/snmp")
    assert r.status_code == 200
    assert auth._slots.value == antes  # vaga devolvida uma vez só (antes subia 1 a cada leitura)
    assert onde["thread"] != threading.main_thread().name and "AnyIO worker" in onde["thread"]  # fora do event loop


def test_release_db_devolve_a_vaga_mesmo_se_o_fechamento_falhar(client):
    import anyio
    from app import auth
    client.get("/devices")  # garante as vagas criadas

    class SessaoQuebrada:
        info = {}

        def close(self):
            raise RuntimeError("falha ao fechar")

    antes = auth._slots.value

    async def cenario():
        await auth._slots.acquire()  # como o get_db faz ao abrir a requisição
        try:
            await auth.release_db(SessaoQuebrada())
        except RuntimeError:
            pass

    anyio.run(cenario)
    assert auth._slots.value == antes
