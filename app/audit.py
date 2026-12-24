import json
import logging
import logging.handlers
import os
from datetime import datetime, timezone

from fastapi import Request

from .db import AuditLog

# Pilar 6: além do banco, cada evento sai como uma linha JSON para arquivo e/ou syslog (cópia fora do banco).
#   AUDIT_LOG_FILE=/var/log/configrack/audit.log   (rotaciona: 5 MB x 5 arquivos)
#   AUDIT_SYSLOG=host:514                         (UDP; para TCP/TLS use um agente, ex.: rsyslog, lendo o arquivo)
# O banco continua sendo a fonte da verdade; falha na exportação não derruba a requisição.
export = logging.getLogger("configrack.audit")
export.propagate = False


def configure_export():
    """Lê o ambiente e (re)monta os destinos. Idempotente."""
    for h in list(export.handlers):
        export.removeHandler(h)
        h.close()
    export.setLevel(logging.INFO)
    if path := os.environ.get("AUDIT_LOG_FILE"):
        export.addHandler(logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8"))
    if target := os.environ.get("AUDIT_SYSLOG"):
        host, _, port = target.rpartition(":")
        export.addHandler(logging.handlers.SysLogHandler(address=(host, int(port))))
    for h in export.handlers:
        h.setFormatter(logging.Formatter("%(message)s"))


configure_export()


def audit(db, event: str, username: str | None = None, ip: str | None = None, detail: str | None = None):
    """Grava e confirma na hora (junto com o que estiver pendente na sessão).
    Se a gravação falhar, a requisição falha: não se age sem deixar rastro."""
    ts = datetime.now(timezone.utc)
    db.add(AuditLog(ts=ts, event=event, username=username, ip=ip, detail=detail))
    db.commit()
    if export.handlers:  # só depois do commit: o log exportado nunca mostra evento que o banco não guardou
        export.info(json.dumps({"ts": ts.isoformat(), "event": event, "username": username, "ip": ip, "detail": detail},
                               ensure_ascii=False))


def ip_of(request: Request) -> str | None:
    # ponytail: IP direto da conexao. Atras de proxy reverso isso vira o IP do proxy;
    # ai configurar o uvicorn com --proxy-headers e --forwarded-allow-ips do proxy (nunca confiar em X-Forwarded-For cru).
    return request.client.host if request.client else None
