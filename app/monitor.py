"""Monitoramento real: verifica os equipamentos cadastrados por conexão TCP e guarda estado e histórico de falhas.

Anti-objetivo: virar scanner de rede. Só conecta nos IPs cadastrados, numa porta cada, e só em MONITOR_ALLOWED_NETS.
"""
import asyncio
import ipaddress
import logging
import os
import time
import weakref
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import delete, func, select

from . import auth
from .audit import audit, ip_of
from .db import Device, DeviceEvent, Metric, Session
from .ratelimit import MONITOR_RUN_PER_MIN, check

router = APIRouter(tags=["monitor"])
log = logging.getLogger("configrack.monitor")
_task: asyncio.Task | None = None  # laço automático, criado no lifespan quando MONITOR=on

KINDS = ("roteador", "switch", "firewall", "access-point", "servidor", "outro")
STATUSES = ("online", "attention", "offline", "no_ip", "unchecked")
DEFAULT_NETS = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"


def allowed_nets() -> list[ipaddress.IPv4Network]:
    """Redes em que o servidor pode conectar. Valor inválido falha em voz alta, como TELEMETRY_RETENTION_DAYS."""
    raw = os.environ.get("MONITOR_ALLOWED_NETS", DEFAULT_NETS)
    try:
        nets = [ipaddress.IPv4Network(x.strip()) for x in raw.split(",") if x.strip()]
    except ValueError:
        raise RuntimeError(f"MONITOR_ALLOWED_NETS inválido: {raw} (use redes IPv4 em CIDR separadas por vírgula)") from None
    if not nets:
        raise RuntimeError("MONITOR_ALLOWED_NETS vazio")
    return nets


def check_ip(ip: str) -> str:
    """IP normalizado, ou ValueError com a mensagem para o usuário."""
    try:
        addr = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        raise ValueError("IP: use um endereço IPv4 (ex.: 192.168.10.1)") from None
    if addr.is_loopback or addr.is_link_local:
        raise ValueError("IP: loopback e link-local não são monitorados")
    if not any(addr in n for n in allowed_nets()):
        raise ValueError("IP fora das redes permitidas (MONITOR_ALLOWED_NETS)")
    return str(addr)


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name, str(default))
    if not raw.isdigit() or not lo <= int(raw) <= hi:
        raise RuntimeError(f"{name} inválido: {raw} (use um número de {lo} a {hi})")
    return int(raw)


def interval_seconds() -> int:
    return _int_env("MONITOR_INTERVAL_SECONDS", 60, 15, 3600)


def attention_ms() -> int:
    return _int_env("MONITOR_ATTENTION_MS", 200, 1, 10000)


def enabled() -> bool:
    raw = os.environ.get("MONITOR", "off")
    if raw not in ("on", "off"):
        raise RuntimeError(f"MONITOR inválido: {raw} (use on ou off)")
    return raw == "on"


async def probe(ip: str, port: int, attempts: int = 3, timeout: float = 2.0) -> tuple[int, float | None]:
    """(conexões que abriram, latência média em ms delas). Abre e fecha a conexão; não envia nada."""
    times = []
    for _ in range(attempts):
        start = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
        except (OSError, asyncio.TimeoutError):
            continue
        times.append((time.perf_counter() - start) * 1000)
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
    return len(times), (round(sum(times) / len(times), 2) if times else None)


def classify(ok: int, attempts: int, latency_ms: float | None, prev_loss: float | None, attention_ms: int) -> str:
    """online: tudo respondeu rápido. offline: nada respondeu nesta rodada E na anterior (anti-oscilação)."""
    if ok == attempts and latency_ms is not None and latency_ms <= attention_ms:
        return "online"
    if ok == 0 and prev_loss == 100:
        return "offline"
    return "attention"


ATTEMPTS = 3
PARALLEL = 20
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _lock() -> asyncio.Lock:
    """Uma rodada por vez (manual e automática não duplicam eventos). Uma trava por laço de eventos."""
    return _locks.setdefault(asyncio.get_running_loop(), asyncio.Lock())


async def run_round(prober=probe) -> dict:
    from .telemetry import retention_days  # import tardio: telemetry importa este módulo
    async with _lock():
        with Session() as s:
            targets = {d.name: (d.id, d.ip, d.check_port) for d in s.scalars(select(Device).where(Device.ip.is_not(None)))}
        att, keep = attention_ms(), retention_days()
        sem, results, blocked = asyncio.Semaphore(PARALLEL), {}, set()

        async def one(name, ip, port):
            try:
                check_ip(ip)  # a lista de redes pode ter mudado depois do cadastro
            except ValueError:
                blocked.add(name)
                return
            async with sem:
                results[name] = await prober(ip, port, ATTEMPTS)

        await asyncio.gather(*(one(name, ip, port) for name, (_, ip, port) in targets.items()))
        notices = []
        checked, changed = 0, 0
        with Session() as s:  # quem foi excluído durante a rodada simplesmente não volta nesta consulta
            linhas = list(s.scalars(select(Device).where(Device.name.in_(list(targets))).with_for_update()))
            # hora tomada DEPOIS da trava: um PATCH que terminou enquanto esperávamos fica antes destes eventos (PR #14)
            now = datetime.now(timezone.utc)
            for d in linhas:
                if (d.id, d.ip, d.check_port) != targets[d.name]:
                    continue
                if d.name in blocked:
                    new, detail = "attention", "IP fora das redes permitidas"
                elif d.name in results:
                    ok, lat = results[d.name]
                    loss = round(100 * (ATTEMPTS - ok) / ATTEMPTS, 2)
                    new = classify(ok, ATTEMPTS, lat, d.loss_percent, att)
                    detail = f"{ok}/{ATTEMPTS} conexões, porta {d.check_port}"
                    d.latency_ms, d.loss_percent = lat, loss
                    s.add(Metric(ts=now, device=d.name, metric="loss_percent", value=loss, source="tcp"))
                    if lat is not None:
                        s.add(Metric(ts=now, device=d.name, metric="latency_ms", value=lat, source="tcp"))
                else:
                    continue
                d.last_check, checked = now, checked + 1
                if new != d.status:
                    if not d.maintenance and (new == "offline" or (d.status == "offline" and new == "online")):
                        notices.append(f"{d.name}: {d.status} → {new}")
                    s.add(DeviceEvent(ts=now, device=d.name, from_status=d.status, to_status=new,
                                      maintenance=bool(d.maintenance), detail=detail))
                    d.status, d.status_since, changed = new, now, changed + 1
            s.execute(delete(Metric).where(Metric.ts < now - timedelta(days=keep)))
            s.commit()
        if notices:
            await asyncio.to_thread(send_notices, notices)
        return {"checked": checked, "changed": changed}


def send_notices(lines):
    """Envia transições já gravadas. A falha do canal não invalida a rodada."""
    import json
    from urllib.error import URLError
    from urllib.request import Request as URLRequest, urlopen

    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return
    # Cada nome tem até 63 caracteres. Os lotes ficam abaixo do limite do Telegram.
    for i in range(0, len(lines), 40):
        payload = json.dumps({"chat_id": chat, "text": "\n".join(lines[i:i + 40])}).encode()
        req = URLRequest(f"https://api.telegram.org/bot{token}/sendMessage", data=payload,
                         headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=4) as response:
                response.read(4096)
        except (URLError, OSError, ValueError):
            log.warning("Falha ao enviar alerta ao Telegram")


@router.post("/monitor/run")
async def run_now(request: Request, user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    check(db, request, "monitor_run", user.username, MONITOR_RUN_PER_MIN, user.username)
    out = await run_round()
    audit(db, "monitor_run", user.username, ip_of(request), f"checked={out['checked']} changed={out['changed']}")
    return out


@router.get("/devices/{name}/events")
def events(name: str, limit: int = Query(50, ge=1, le=500), _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    if not db.scalar(select(Device.id).where(Device.name == name)):
        raise HTTPException(404, "Equipamento não encontrado")
    rows = db.scalars(select(DeviceEvent).where(DeviceEvent.device == name).order_by(DeviceEvent.id.desc()).limit(limit))
    return [{"ts": e.ts.isoformat(), "from_status": e.from_status, "to_status": e.to_status,
             "maintenance": bool(e.maintenance), "detail": e.detail} for e in rows]


async def loop(stop: asyncio.Event, round_fn=None) -> None:
    """Roda uma rodada a cada interval_seconds() até `stop`. Erro numa rodada vai para o log e o laço continua."""
    round_fn = round_fn or run_round
    while not stop.is_set():
        try:
            await round_fn()
        except Exception:
            log.exception("rodada do monitor falhou; tentando de novo no próximo intervalo")
        try:
            await asyncio.wait_for(stop.wait(), interval_seconds())
        except asyncio.TimeoutError:
            pass


# ---------- painel: linha do tempo de estados e disponibilidade (fase 4) ----------
UP = ("online", "attention")  # respondeu na porta TCP (atenção = lento ou perda parcial, mas no ar)
DOWN = ("offline",)           # sem estado conhecido (unchecked, no_ip) fica fora da conta


def _utc(ts: datetime) -> datetime:
    """SQLite devolve datetime sem fuso (gravado em UTC); PostgreSQL devolve com fuso."""
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


UNKNOWN_FIRST = ("unchecked", "no_ip")  # "atenção" logo depois destes = primeira verificação falhou, não "no ar"


def timeline(events: list[tuple], current: str, start: datetime, now: datetime, current_maint: bool = False,
             start_maint: bool = False) -> dict:
    """Trechos de estado entre `start` e `now` e a disponibilidade no período.

    events: (ts, from_status, to_status, maintenance) em ordem cronológica, só os que caem dentro da janela.
    O estado no início da janela é o from_status do primeiro evento; sem eventos, é o estado atual.
    Um trecho que começou com o equipamento em manutenção fica marcado e sai da conta: queda planejada não é falha.
    start_maint = se estava em manutenção no início da janela (último evento antes dela) (BUG-006).
    Um trecho "atenção" que vem logo depois de "não verificado" ou "sem IP" quer dizer que a primeira verificação
    falhou; ele não conta como no ar (N1: um equipamento que nunca respondeu não pode aparecer com 100%).
    disponibilidade = tempo em UP ÷ tempo em UP ou DOWN. Sem tempo medido, None (não 100%).
    """
    state, maint = (events[0][1], bool(start_maint)) if events else (current, current_maint)
    previous = None
    cursor, segments = start, []
    for ts, _, to, in_maint in events:
        ts = min(max(_utc(ts), start), now)
        if ts > cursor:
            segments.append({"status": state, "start": cursor, "end": ts, "maintenance": maint, "after": previous})
        if to != state:  # evento só de manutenção (mesmo estado) não apaga de onde o estado veio (PR #14)
            previous = state
        state, maint, cursor = to, bool(in_maint), ts
    if now > cursor:
        segments.append({"status": state, "start": cursor, "end": now, "maintenance": maint, "after": previous})
    counted = [s for s in segments if not s["maintenance"]
               and not (s["status"] == "attention" and s["after"] in UNKNOWN_FIRST)]
    up = sum((s["end"] - s["start"]).total_seconds() for s in counted if s["status"] in UP)
    down = sum((s["end"] - s["start"]).total_seconds() for s in counted if s["status"] in DOWN)
    return {
        "availability": round(100 * up / (up + down), 2) if up + down else None,
        "downtime_seconds": int(down),
        "segments": [{"status": s["status"], "start": s["start"].isoformat(), "end": s["end"].isoformat(),
                      "maintenance": s["maintenance"]} for s in segments],
    }


@router.get("/monitor/overview")
def overview(hours: int = Query(24, ge=1, le=24 * 30), _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    """Painel: por equipamento, a linha do tempo de estados e a disponibilidade nas últimas `hours` horas."""
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    by_device: dict[str, list] = {}
    for e in db.scalars(select(DeviceEvent).where(DeviceEvent.ts >= start).order_by(DeviceEvent.ts, DeviceEvent.id)):
        by_device.setdefault(e.device, []).append((e.ts, e.from_status, e.to_status, e.maintenance))
    # manutenção no início da janela = a do último evento antes dela (BUG-006)
    last_before = select(func.max(DeviceEvent.id)).where(DeviceEvent.ts < start).group_by(DeviceEvent.device)
    maint_at_start = {e.device: bool(e.maintenance) for e in db.scalars(select(DeviceEvent).where(DeviceEvent.id.in_(last_before)))}
    devices = []
    for d in db.scalars(select(Device).order_by(Device.site, Device.floor, Device.name)):
        current = "no_ip" if not d.ip else d.status
        devices.append({"name": d.name, "site": d.site, "floor": d.floor, "kind": d.kind, "status": current,
                        "maintenance": bool(d.maintenance), **timeline(by_device.get(d.name, []), current, start, now, bool(d.maintenance),
                                                 maint_at_start.get(d.name, False))})
    return {"start": start.isoformat(), "end": now.isoformat(), "hours": hours, "devices": devices}
