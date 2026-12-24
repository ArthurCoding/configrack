"""Eventos de entrada da WAN do pfSense. Coletor independente: python -m app.soc."""
import ipaddress
import logging
import os
import re
import socket
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from . import auth
from .db import FirewallEvent, Session

router = APIRouter(tags=["soc"])
log = logging.getLogger("configrack.soc")
BSD = re.compile(r"^(?:<\d{1,3}>)?[A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d (?:\S+ )?filterlog(?:\[\d+\])?:\s*(.+)$")
RFC5424 = re.compile(r"^<\d{1,3}>1 \S+ \S+ filterlog \S+ \S+ (?:-|(?:\[(?:\\.|[^\]\\])*\])+) (.+)$")


def sources():
    """Mapeamento IP de origem UDP = interface WAN, um par por firewall."""
    result = {}
    for entry in os.getenv("PFSENSE_SOURCES", "").split(","):
        if not entry.strip():
            continue
        host, sep, wan = entry.strip().partition("=")
        host = str(ipaddress.IPv4Address(host.strip()))
        wan = wan.strip()
        if not sep or not re.fullmatch(r"[\w.-]{1,32}", wan, re.ASCII) or host in result:
            raise ValueError("PFSENSE_SOURCES exige pares IPv4=interface únicos")
        result[host] = wan
    return result


def parse(packet, peer, allowed):
    if peer not in allowed or len(packet) > 8192 or b"\x00" in packet:
        return None
    line = packet.decode("ascii", errors="replace").rstrip("\r\n")
    match = BSD.fullmatch(line) or RFC5424.fullmatch(line)
    if not match:
        return None
    f = match[1].split(",")
    try:
        if f[4] != allowed[peer] or f[6] not in ("pass", "block") or f[7] != "in":
            return None
        if f[8] == "4":
            proto, first_ip = int(f[15]), 18
        elif f[8] == "6":
            proto, first_ip = int(f[13]), 15
        else:
            return None
        src, dst = (ipaddress.ip_address(f[i]) for i in (first_ip, first_ip + 1))
        if src.version != int(f[8]) or dst.version != src.version or not 0 <= proto <= 255:
            return None
        sport = dport = None
        if proto in (6, 17) and not (src.version == 4 and int(f[13]) > 0):
            sport, dport = int(f[first_ip + 2]), int(f[first_ip + 3])
            if not (0 <= sport <= 65535 and 0 <= dport <= 65535):
                return None
        return dict(firewall=peer, interface=f[4], action=f[6], src=str(src), dst=str(dst),
                    protocol=proto, sport=sport, dport=dport, tracker=f[3][:32],
                    received=datetime.now(timezone.utc))
    except (ValueError, IndexError):
        return None


def collect(sock, allowed, days, stop=lambda: False):
    sock.settimeout(0.5)
    batch = []
    flush = purge = time.monotonic()
    while not stop():
        try:
            data, peer = sock.recvfrom(8193)
            event = parse(data, peer[0], allowed)
            if event:
                batch.append(event)
        except socket.timeout:
            pass
        now = time.monotonic()
        if now < purge and len(batch) < 128 and (not batch or now < flush):
            continue
        try:
            with Session.begin() as db:
                if batch:
                    db.add_all(FirewallEvent(**e) for e in batch)
                if now >= purge:
                    db.execute(delete(FirewallEvent).where(FirewallEvent.received < datetime.now(timezone.utc) - timedelta(days=days)))
            purge = now + 300 if now >= purge else purge
        except SQLAlchemyError:
            log.error("Falha no banco do SOC. Eventos descartados nesta gravação: %d", len(batch))
            purge = now + 5
        batch.clear()
        flush = now + 0.5


def repeated_blocks(events):
    """Resume somente os bloqueios da página consultada, em intervalos fixos de cinco minutos."""
    groups = {}
    for event in events:
        if event["action"] != "block":
            continue
        addr = ipaddress.ip_address(event["src"])
        net = str(ipaddress.ip_network((addr, 24 if addr.version == 4 else 64), strict=False))
        bucket = int(datetime.fromisoformat(event["received"]).timestamp()) // 300
        key = (bucket, net, event["firewall"], event["interface"], event["dst"], event["protocol"], event["dport"])
        if key not in groups:
            groups[key] = {field: event[field] for field in ("firewall", "interface", "dst", "protocol", "dport")}
            groups[key].update(network=net, count=0, first=event["received"], last=event["received"])
        group = groups[key]
        group["count"] += 1
        group["first"] = min(group["first"], event["received"])
        group["last"] = max(group["last"], event["received"])
    return sorted((g for g in groups.values() if g["count"] > 1), key=lambda g: g["last"], reverse=True)


@router.get("/soc/events")
def history(ip: str = Query("", max_length=45), action: str = Query("", pattern="^(pass|block)?$"),
            limit: int = Query(100, ge=1, le=500), _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    q = select(FirewallEvent)
    if ip:
        try:
            addr = str(ipaddress.ip_address(ip))
        except ValueError:
            raise HTTPException(422, "Informe um endereço IPv4 ou IPv6 válido") from None
        q = q.where(or_(FirewallEvent.src == addr, FirewallEvent.dst == addr))
    if action:
        q = q.where(FirewallEvent.action == action)
    try:
        configured = sources()
    except ValueError as exc:  # configuração errada: mensagem clara em vez de 500 a cada atualização (BUG-008)
        raise HTTPException(503, f"Configuração do SOC inválida: {exc}") from None
    rows = db.scalars(q.order_by(FirewallEvent.id.desc()).limit(limit))
    def utc(ts):
        # SQLite devolve sem fuso (gravado em UTC); PostgreSQL devolve com o fuso da sessão: converter, não trocar.
        if ts is None:
            return None
        return (ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)).isoformat()
    last = dict(db.execute(select(FirewallEvent.firewall, func.max(FirewallEvent.received)).group_by(FirewallEvent.firewall)).all())
    events = [{"received": utc(e.received), "firewall": e.firewall, "interface": e.interface,
               "action": e.action, "src": e.src, "dst": e.dst, "sport": e.sport, "dport": e.dport,
               "protocol": e.protocol, "tracker": e.tracker} for e in rows]
    return {"sources": [{"ip": k, "wan": wan, "last_event": utc(last.get(k))} for k, wan in configured.items()],
            "events": events, "repeated_blocks": repeated_blocks(events)}


def main():
    allowed = sources()
    days = int(os.getenv("PFSENSE_RETENTION_DAYS", "30"))
    if not allowed or not 1 <= days <= 3650:
        raise SystemExit("Configure PFSENSE_SOURCES e retenção de 1 a 3650 dias")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((os.getenv("PFSENSE_BIND", "127.0.0.1"), int(os.getenv("PFSENSE_PORT", "5514"))))
        collect(sock, allowed, days)


if __name__ == "__main__":
    main()
