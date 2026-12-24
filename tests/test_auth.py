import os
import subprocess
import sys
import time

import jwt
import pyotp
from sqlalchemy import select

from app.db import Session, User

ROOT = os.path.dirname(os.path.dirname(__file__))
WRONG = "errada-errada-1"


def test_routes_require_valid_session(anon):
    assert anon.post("/validate", json={}).status_code == 401
    assert anon.post("/generate/mikrotik", json={}).status_code == 401
    anon.cookies.set("session", "lixo")
    assert anon.post("/validate", json={}).status_code == 401
    forged = jwt.encode({"sub": "operador", "exp": int(time.time()) + 600}, "outro-segredo" * 4, algorithm="HS256")
    anon.cookies.set("session", forged)  # assinado com chave errada
    assert anon.post("/validate", json={}).status_code == 401


def test_login_errors_are_generic(anon, secrets, login):
    a = login(anon, "operador", secrets["op"], password=WRONG)
    b = login(anon, "naoexiste")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_mfa_required_and_replay_blocked(anon, secrets, login):
    assert login(anon, "operador").status_code == 401  # senha certa, sem código
    code = pyotp.TOTP(secrets["op"]).now()
    assert login(anon, "operador", code=code).status_code == 200
    anon.post("/auth/logout")
    assert login(anon, "operador", code=code).status_code == 401  # mesmo código de novo = replay


def test_lockout_after_five_failures(anon, login):
    for _ in range(5):
        login(anon, "leitor", password=WRONG)
    assert login(anon, "leitor").status_code == 401  # senha certa, mas conta bloqueada


def test_roles(anon, login):
    assert login(anon, "leitor").status_code == 200
    assert anon.post("/validate", json={}).status_code == 422  # autorizado (falhou só no corpo vazio)
    assert anon.post("/generate/mikrotik", json={}).status_code == 403  # viewer não gera


def test_cookie_flags_and_data_at_rest(anon, secrets, login):
    sc = login(anon, "operador", secrets["op"]).headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc
    with Session() as s:
        u = s.scalar(select(User).where(User.username == "operador"))
    assert u.password_hash.startswith("$argon2") and secrets["op"] not in u.totp_secret


def test_refuses_to_start_without_jwt_secret():
    env = {k: v for k, v in os.environ.items() if k != "JWT_SECRET"}
    r = subprocess.run([sys.executable, "-c", "import app.auth"], env=env, cwd=ROOT, capture_output=True)
    assert r.returncode != 0 and b"JWT_SECRET" in r.stderr
