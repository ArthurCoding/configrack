"""Consulta de leitura via Net-SNMP. O agente usa um perfil authPriv provisionado no servidor."""
import os
import subprocess

from fastapi import HTTPException

UPTIME = ".1.3.6.1.2.1.1.3"
CPU = ".1.3.6.1.2.1.25.3.3.1.2"
PORTS = {
    "oper_status": ".1.3.6.1.2.1.2.2.1.8",
    "rx_octets": ".1.3.6.1.2.1.31.1.1.1.6",
    "tx_octets": ".1.3.6.1.2.1.31.1.1.1.10",
}


def read_column(ip, oid):
    # -OnQet: OID numérica, valor sem tipo, enumeração inteira e ticks numéricos.
    args = ["snmpbulkwalk", "-v3", "-l", "authPriv", "-OnQet", "-t", "1", "-r", "0", ip, oid]
    try:
        output = subprocess.run(args, capture_output=True, timeout=5, check=True).stdout
    except FileNotFoundError:
        raise HTTPException(503, "Instale o cliente Net-SNMP no servidor") from None
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(502, "Falha na consulta SNMPv3. Confira o agente e o perfil authPriv.") from None
    values = {}
    for line in output.decode("ascii", errors="replace").splitlines():
        key, _, raw = line.partition(" = ")
        suffix = key.removeprefix(oid + ".")
        if key.startswith(oid + ".") and suffix.isdecimal() and raw.isdecimal():
            values[int(suffix)] = int(raw)
    return values


def enabled() -> bool:
    return os.getenv("SNMP_ENABLED", "off") == "on"


def snapshot(ip):
    if not enabled():
        raise HTTPException(503, "SNMPv3 desativado no servidor")
    uptime = read_column(ip, UPTIME).get(0)
    cpu = read_column(ip, CPU)
    ports = {}
    for key, oid in PORTS.items():
        for index, value in read_column(ip, oid).items():
            # Counter64 pode exceder Number.MAX_SAFE_INTEGER no navegador.
            ports.setdefault(index, {"index": index})[key] = value if key == "oper_status" else str(value)
    if uptime is None and not ports and not cpu:
        raise HTTPException(502, "O agente não retornou as OIDs consultadas")
    return {"uptime_seconds": None if uptime is None else uptime / 100,
            "cpu_percent": sum(cpu.values()) / len(cpu) if cpu else None,
            "ports": [ports[i] for i in sorted(ports)]}
