import os
import tempfile

from cryptography.fernet import Fernet

# O ambiente precisa existir antes de importar a aplicação (pilar 1: segredos só via env).
os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/test.db"),  # TEST_DATABASE_URL: roda contra Postgres real
    JWT_SECRET="t" * 48,
    TOTP_ENC_KEY=Fernet.generate_key().decode(),
    COOKIE_SECURE="false",
)

import pyotp  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import create_user  # noqa: E402
from app.db import Base, Session, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app import ratelimit  # noqa: E402

PW = "senha-de-teste-123"


@pytest.fixture
def secrets():
    """Banco limpo com 3 usuários: operador e admin (MFA) e leitor (sem MFA). Devolve os segredos TOTP."""
    ratelimit.reset()  # contadores em memória não podem vazar de um teste para o outro
    Base.metadata.drop_all(engine)
    init_db()
    with Session() as s:
        return {
            "op": create_user(s, "operador", PW, "operator"),
            "ad": create_user(s, "admin", PW, "admin"),
            "vi": create_user(s, "leitor", PW, "viewer", mfa=False),
        }


@pytest.fixture
def anon(secrets):
    return TestClient(app)


@pytest.fixture
def login():
    def do(c, username, secret=None, password=PW, code=None):
        code = code or (pyotp.TOTP(secret).now() if secret else None)
        return c.post("/auth/login", json={"username": username, "password": password, "totp": code})
    return do


@pytest.fixture
def client(anon, secrets, login):
    """Cliente já logado como operador."""
    assert login(anon, "operador", secrets["op"]).status_code == 200
    return anon
