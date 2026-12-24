"""Observabilidade (fecha o ciclo: planejar, implantar, monitorar).

Hoje só existe a fonte "simulated": não há equipamento acessível. Cada amostra guarda a sua `source`, então dado
simulado nunca passa por real. O coletor real (SNMPv3 authPriv, somente leitura, consulta feita pelo servidor) entra
como uma nova função em COLLECTORS quando houver um equipamento de laboratório e as OIDs/campos conferidos na
documentação oficial de cada vendor. Credenciais SNMP futuras ficam no ambiente, nunca no banco (pilar 1).
"""
import os
import random
import re
import threading
from datetime import datetime, timedelta, timezone

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from . import auth, monitor
from .audit import audit, ip_of
from .db import Device, DeviceEvent, Metric
from .drivers import DRIVERS
from .models import HOST, Strict
from .ratelimit import COLLECT_PER_MIN, check

router = APIRouter(tags=["telemetry"])


def simulated(device: str, now: datetime) -> dict[str, float]:
    """Valores plausíveis e reproduzíveis (mesmo equipamento e mesmo minuto = mesmos números). NÃO são medições."""
    r = random.Random(f"{device}:{int(now.timestamp() // 60)}")
    return {
        "cpu_percent": round(r.uniform(2, 60), 1),
        "memory_percent": round(r.uniform(20, 70), 1),
        "traffic_in_mbps": round(r.uniform(0, 400), 1),
        "traffic_out_mbps": round(r.uniform(0, 400), 1),
    }


COLLECTORS = {"simulated": simulated}


def source() -> str:
    name = os.environ.get("TELEMETRY_SOURCE", "simulated")
    if name not in COLLECTORS:
        raise RuntimeError(f"TELEMETRY_SOURCE inválido: {name} (disponíveis: {', '.join(COLLECTORS)})")
    return name


def retention_days() -> int:
    """Amostras mais antigas que isto são apagadas a cada coleta. Valor inválido falha em voz alta."""
    raw = os.environ.get("TELEMETRY_RETENTION_DAYS", "30")
    if not raw.isdigit() or not 1 <= int(raw) <= 3650:
        raise RuntimeError(f"TELEMETRY_RETENTION_DAYS inválido: {raw} (use um número de 1 a 3650)")
    return int(raw)


FREE = re.compile(r"^[\w .,/()#-]*$")  # modelo, sede e piso: texto livre com caracteres seguros (unicode permitido)


class DevicePatch(Strict):
    """Campos editáveis do inventário. O nome não muda (é a chave usada nas amostras e nos eventos)."""
    vendor: str | None = None
    ip: str | None = None
    kind: str | None = None
    model: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    floor: str | None = Field(default=None, max_length=16)
    check_port: int | None = Field(default=None, ge=1, le=65535)
    maintenance: bool | None = None

    @field_validator("vendor")
    @classmethod
    def _vendor(cls, v):
        if v is not None and v not in DRIVERS:
            raise ValueError(f"vendor sem driver; disponíveis: {', '.join(DRIVERS)} (ou nulo para sem driver)")
        return v

    @field_validator("ip")
    @classmethod
    def _ip(cls, v):
        return None if v is None else monitor.check_ip(v)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v is not None and v not in monitor.KINDS:
            raise ValueError(f"tipo inválido; use: {', '.join(monitor.KINDS)}")
        return v

    @field_validator("model", "site", "floor")
    @classmethod
    def _free(cls, v):
        if v is not None and not FREE.fullmatch(v):
            raise ValueError("use letras, números, espaço e . , / ( ) # -")
        return v


class DeviceIn(DevicePatch):
    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not HOST.fullmatch(v):
            raise ValueError("nome do equipamento: letras, números e hífen (1 a 63 caracteres)")
        return v


def device_dict(d: Device) -> dict:
    iso = lambda t: t.isoformat() if t else None
    return {
        "name": d.name, "vendor": d.vendor or None, "ip": d.ip, "kind": d.kind, "model": d.model, "site": d.site,
        "floor": d.floor, "check_port": d.check_port, "maintenance": bool(d.maintenance),
        "status": "no_ip" if not d.ip else d.status, "status_since": iso(d.status_since),
        "last_check": iso(d.last_check), "latency_ms": d.latency_ms, "loss_percent": d.loss_percent,
    }


def _apply(d: Device, data: dict) -> None:
    for k, v in data.items():
        setattr(d, k, "" if k == "vendor" and v is None else v)


def _row(m: Metric) -> dict:
    return {"ts": m.ts.isoformat(), "device": m.device, "metric": m.metric, "value": m.value, "source": m.source}


@router.post("/devices", status_code=201)
def add_device(body: DeviceIn, request: Request, user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    d = Device(name=body.name)
    _apply(d, body.model_dump(exclude={"name"}, exclude_none=True) | {"vendor": body.vendor})
    db.add(d)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Equipamento já cadastrado")
    audit(db, "device_created", user.username, ip_of(request), f"{body.name} vendor={body.vendor or '-'} ip={body.ip or '-'}")
    return device_dict(d)


@router.get("/devices")
def list_devices(_=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    return [device_dict(d) for d in db.scalars(select(Device).order_by(Device.name))]


def _get(db, name: str) -> Device:
    d = db.scalar(select(Device).where(Device.name == name))
    if not d:
        raise HTTPException(404, "Equipamento não encontrado")
    return d


@router.patch("/devices/{name}")
def edit_device(name: str, body: DevicePatch, request: Request, user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    d = db.scalar(select(Device).where(Device.name == name).with_for_update())
    if d is None:
        raise HTTPException(404, "Equipamento nao encontrado")
    data = body.model_dump(exclude_unset=True)
    for field, value in data.items():
        if value is None and field not in ("ip", "vendor"):
            raise HTTPException(422, f"{field} exige um valor")
    if any(key in data and data[key] != getattr(d, key) for key in ("ip", "check_port")):
        d.status = "unchecked"
        d.status_since = d.last_check = d.loss_percent = d.latency_ms = None
    marcar = "maintenance" in data and bool(data["maintenance"]) != bool(d.maintenance)
    _apply(d, data)
    if marcar:
        # Fronteira da manutenção na linha do tempo: um evento sem troca de estado, só com a nova marca.
        # Sem ele, a manutenção só começava ou acabava na próxima mudança de estado (achado do CodeRabbit Verify, PR #14).
        db.add(DeviceEvent(ts=datetime.now(timezone.utc), device=name, from_status=d.status, to_status=d.status,
                           maintenance=bool(d.maintenance),
                           detail="manutenção ligada" if d.maintenance else "manutenção desligada"))
    db.commit()
    audit(db, "device_updated", user.username, ip_of(request), f"{name} campos={','.join(sorted(data)) or '-'}")
    return device_dict(d)


# Cada leitura SNMP segura a vaga de banco da requisição por até ~25 s (5 consultas de 5 s).
# Com release_db, a vaga é liberada ANTES da chamada de rede, não segurando o pool durante o SNMP.
# SNMP_PARALLEL mantido como limite de segurança adicional (BUG-002).
SNMP_PARALLEL = threading.BoundedSemaphore(2)


@router.post("/devices/{name}/snmp")
async def snmp_snapshot(name: str, request: Request, user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    from .snmp import enabled, snapshot
    if not enabled():
        raise HTTPException(503, "SNMPv3 desativado no servidor")
    device = _get(db, name)
    if not device.ip:
        raise HTTPException(422, "Cadastre um IP para consultar o equipamento")
    try:
        ip = monitor.check_ip(device.ip)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    check(db, request, "snmp_read", user.username, COLLECT_PER_MIN, user.username)
    if not SNMP_PARALLEL.acquire(blocking=False):
        raise HTTPException(429, "Já há leituras SNMP em andamento. Tente de novo em alguns segundos.")
    try:
        audit(db, "snmp_read", user.username, ip_of(request), name)
        # Libera a sessão e a vaga do pool ANTES da operação de rede demorada (BUG-002)
        await auth.release_db(db)
        # snmpbulkwalk é bloqueante (até ~25 s): roda numa thread, nunca no event loop (senão o servidor inteiro trava)
        return await anyio.to_thread.run_sync(snapshot, ip)
    finally:
        SNMP_PARALLEL.release()


@router.delete("/devices/{name}", status_code=204)
def delete_device(name: str, request: Request, user=Depends(auth.require("admin")), db=Depends(auth.get_db)):
    db.delete(_get(db, name))
    db.execute(delete(DeviceEvent).where(DeviceEvent.device == name))
    db.execute(delete(Metric).where(Metric.device == name))  # senão um nome reaproveitado herda o histórico (BUG-009)
    db.commit()
    audit(db, "device_deleted", user.username, ip_of(request), name)


@router.post("/telemetry/collect")
def collect(request: Request, user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    check(db, request, "collect", user.username, COLLECT_PER_MIN, user.username)
    src, now, keep = source(), datetime.now(timezone.utc), retention_days()
    devices = list(db.scalars(select(Device)))
    for d in devices:
        for metric, value in COLLECTORS[src](d.name, now).items():
            db.add(Metric(ts=now, device=d.name, metric=metric, value=value, source=src))
    # Retenção: expurgo junto da coleta, sem job separado. Sem coleta, nada cresce, então nada a apagar.
    purged = db.execute(delete(Metric).where(Metric.ts < now - timedelta(days=keep))).rowcount
    db.commit()
    audit(db, "telemetry_collect", user.username, ip_of(request), f"source={src} devices={len(devices)} purged={purged}")
    return {"source": src, "devices": len(devices)}


@router.get("/telemetry/latest")
def latest(_=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    newest = select(func.max(Metric.id)).group_by(Metric.device, Metric.metric)
    rows = db.scalars(select(Metric).where(Metric.id.in_(newest)).order_by(Metric.device, Metric.metric))
    return [_row(m) for m in rows]


@router.get("/telemetry/{device}")
def history(device: str, metric: str | None = Query(None, max_length=32), limit: int = Query(100, ge=1, le=1000),
            _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    q = select(Metric).where(Metric.device == device)
    if metric:
        q = q.where(Metric.metric == metric)
    return [_row(m) for m in db.scalars(q.order_by(Metric.id.desc()).limit(limit))]
