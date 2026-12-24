from fastapi.testclient import TestClient
from test_audit import WRONG, rows
from test_core import BASE

from app import ratelimit
from app.main import app


def test_login_limited_per_ip_with_retry_after_and_single_log_line(anon, login):
    last = None
    codes = []
    for _ in range(14):
        last = login(anon, "naoexiste", password=WRONG)
        codes.append(last.status_code)
    assert codes == [401] * 10 + [429] * 4
    assert 1 <= int(last.headers["retry-after"]) <= 60
    assert login(anon, "leitor").status_code == 429  # até a senha certa é barrada durante o bloqueio
    limited = [r for r in rows() if r[0] == "rate_limited"]
    assert limited == [("rate_limited", None, "testclient", "login limite=10/60s")]  # 5 bloqueios, 1 linha de log


def test_generate_limited_per_user_not_global(anon, secrets, login):
    assert login(anon, "operador", secrets["op"]).status_code == 200
    codes = [anon.post("/generate/mikrotik", json=BASE).status_code for _ in range(32)]
    assert codes == [200] * 30 + [429] * 2
    assert ("rate_limited", "operador", "testclient", "generate limite=30/60s") in rows()
    other = TestClient(app)  # outro usuário não é afetado pelo bloqueio do operador
    assert login(other, "admin", secrets["ad"]).status_code == 200
    assert other.post("/generate/mikrotik", json=BASE).status_code == 200


def test_limit_reopens_after_window(anon, login, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(ratelimit, "_now", lambda: t[0])
    for _ in range(10):
        login(anon, "naoexiste", password=WRONG)
    assert login(anon, "leitor").status_code == 429
    t[0] += ratelimit.WINDOW + 1
    assert login(anon, "leitor").status_code == 200


def test_prune_drops_expired_keys_only(monkeypatch):
    ratelimit.reset()  # este teste não usa a fixture que zera os contadores
    t = [0.0]
    monkeypatch.setattr(ratelimit, "_now", lambda: t[0])
    ratelimit._hits[("login", "velho")].append(0.0)
    t[0] = 100.0
    ratelimit._hits[("login", "novo")].append(100.0)
    ratelimit._prune(t[0])
    assert list(ratelimit._hits) == [("login", "novo")]
