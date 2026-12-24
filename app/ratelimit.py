"""Pilar 7: limite de requisições em janela deslizante de 60 s, por chave (IP no login, usuário na geração).

ponytail: contadores em memória, por processo. Com vários workers do uvicorn o limite efetivo
multiplica pelo número de workers; trocar por Redis (já previsto na stack) se escalar.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .audit import audit, ip_of

WINDOW = 60
LOGIN_PER_MIN = 10
GENERATE_PER_MIN = 30
COLLECT_PER_MIN = 12
MONITOR_RUN_PER_MIN = 6
MAX_KEYS = 10_000  # teto de chaves guardadas; acima disso limpa as expiradas

_hits: dict[tuple, deque] = defaultdict(deque)
_logged: dict[tuple, float] = {}
_lock = threading.Lock()


def _now() -> float:  # indireção só para os testes controlarem o relógio
    return time.monotonic()


def reset():
    with _lock:
        _hits.clear()
        _logged.clear()


def _prune(now: float):
    for k in [k for k, q in _hits.items() if not q or now - q[-1] > WINDOW]:
        del _hits[k]
    for k in [k for k, t in _logged.items() if now - t > WINDOW]:
        del _logged[k]


def check(db, request: Request, scope: str, key: str, limit: int, username: str | None = None):
    """Conta a requisição. Acima do limite: 429 + Retry-After, e UM evento rate_limited por janela
    (assim um atacante não consegue inundar a trilha de auditoria com milhares de linhas)."""
    now = _now()
    k = (scope, key)
    with _lock:
        if len(_hits) > MAX_KEYS:
            _prune(now)
        q = _hits[k]
        while q and now - q[0] > WINDOW:
            q.popleft()
        if len(q) < limit:
            q.append(now)
            return
        retry = int(WINDOW - (now - q[0])) + 1
        last = _logged.get(k)
        first_block = last is None or now - last > WINDOW
        if first_block:
            _logged[k] = now
    if first_block:
        audit(db, "rate_limited", username, ip_of(request), f"{scope} limite={limit}/{WINDOW}s")
    raise HTTPException(429, "Muitas requisições. Tente novamente em instantes.", headers={"Retry-After": str(retry)})
