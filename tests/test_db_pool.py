"""Conexões com o banco: pool limitado por padrão, pooler externo opcional e 503 quando o pool esgota."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import NullPool, QueuePool

from app import auth
from app.db import engine_options
from app.main import app

PG = "postgresql+psycopg://configrack:x@127.0.0.1:5432/configrack"


def test_sqlite_mantem_padrao():
    assert engine_options("sqlite:///x.db", {}) == {"pool_pre_ping": True}


def test_postgres_pool_limitado_por_padrao():
    o = engine_options(PG, {})
    assert (o["pool_size"], o["max_overflow"], o["pool_timeout"], o["pool_recycle"]) == (5, 5, 10, 1800)
    assert o["pool_pre_ping"] and o["pool_use_lifo"]
    assert o["connect_args"]["connect_timeout"] == 5
    assert o["connect_args"]["options"] == "-c idle_in_transaction_session_timeout=60000"


def test_postgres_limites_vindos_do_ambiente():
    o = engine_options(PG, {"DB_POOL_SIZE": "2", "DB_MAX_OVERFLOW": "0", "DB_POOL_TIMEOUT": "3",
                            "DB_POOL_RECYCLE": "300", "DB_IDLE_IN_TRANSACTION_TIMEOUT": "15"})
    assert (o["pool_size"], o["max_overflow"], o["pool_timeout"], o["pool_recycle"]) == (2, 0, 3, 300)
    assert o["connect_args"]["options"].endswith("=15000")


def test_modo_external_nao_guarda_conexao():
    o = engine_options(PG, {"DB_POOL_MODE": "external"})
    assert o["poolclass"] is NullPool
    assert o["connect_args"]["prepare_threshold"] is None  # PgBouncer em modo transaction
    assert "options" not in o["connect_args"]  # PgBouncer recusa parâmetros de inicialização desconhecidos


def test_engine_real_aceita_as_opcoes():
    # create_engine não conecta; confere que o SQLAlchemy aceita a combinação de argumentos.
    assert isinstance(create_engine(PG, **engine_options(PG, {})).pool, QueuePool)
    assert isinstance(create_engine(PG, **engine_options(PG, {"DB_POOL_MODE": "external"})).pool, NullPool)


@pytest.mark.parametrize("env", [{"DB_POOL_SIZE": "0"}, {"DB_POOL_SIZE": "abc"}, {"DB_MAX_OVERFLOW": "-1"},
                                 {"DB_POOL_MODE": "outro"}])
def test_valor_invalido_falha_cedo(env):
    with pytest.raises(ValueError):
        engine_options(PG, env)


def test_pool_esgotado_responde_503(secrets):
    def esgotado():
        raise PoolTimeout("QueuePool limit reached")
        yield  # noqa: unreachable — mantém a assinatura de gerador do get_db

    app.dependency_overrides[auth.get_db] = esgotado
    try:
        c = TestClient(app)
        c.cookies.set("session", "x")
        r = c.get("/topologies")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"


def test_vagas_de_requisicao_igual_a_capacidade_do_pool():
    from app.db import request_limits
    assert request_limits(PG, {}) == (10, 10)
    assert request_limits(PG, {"DB_POOL_SIZE": "8", "DB_MAX_OVERFLOW": "2", "DB_POOL_TIMEOUT": "4"}) == (10, 4)
    assert request_limits(PG, {"DB_POOL_MODE": "external", "DB_POOL_SIZE": "3", "DB_MAX_OVERFLOW": "0"}) == (3, 10)
    assert request_limits("sqlite:///x.db", {}) == (15, 10)
