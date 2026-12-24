import os
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool


def _int_env(env, name: str, default: int, minimum: int = 0) -> int:
    raw = env.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} precisa ser um número inteiro") from None
    if value < minimum:
        raise ValueError(f"{name} precisa ser no mínimo {minimum}")
    return value


def engine_options(url: str, env=os.environ) -> dict:
    """Configuração das conexões, lida do ambiente (nenhuma credencial aqui; a senha só existe dentro da URL).

    Uma engine por processo e uma sessão por requisição (auth.get_db), devolvida ao pool ao fim da requisição.
    Limite por processo = DB_POOL_SIZE + DB_MAX_OVERFLOW; somado entre processos (workers do uvicorn, réplicas),
    precisa ficar abaixo do max_connections do Postgres (100 por padrão), com folga para administração.

    DB_POOL_MODE=queue (padrão): o pool fica no app. Conexões além de DB_POOL_SIZE são fechadas ao serem devolvidas,
    e as que passam de DB_POOL_RECYCLE segundos são trocadas antes do uso.
    DB_POOL_MODE=external: o app não guarda conexão (NullPool) e quem segura o limite é o pooler externo
    (PgBouncer em modo transaction, ver docker-compose.yml). Use quando houver muitas instâncias ou execução serverless.
    """
    if not url.startswith("postgresql"):
        return {"pool_pre_ping": True}  # SQLite do iniciar.py e dos testes: arquivo local, sem rede nem limite de conexões
    connect_args = {
        "connect_timeout": _int_env(env, "DB_CONNECT_TIMEOUT", 5, 1),
        "application_name": "netconfig-pro",  # identifica as conexões do app em pg_stat_activity
    }
    mode = env.get("DB_POOL_MODE", "queue").strip() or "queue"
    if mode == "external":
        # PgBouncer em modo transaction não mantém prepared statements entre transações: o psycopg não deve criá-los.
        connect_args["prepare_threshold"] = None
        return {"poolclass": NullPool, "connect_args": connect_args}
    if mode != "queue":
        raise ValueError("DB_POOL_MODE precisa ser 'queue' ou 'external'")
    # Rede de segurança contra vazamento: transação esquecida aberta é encerrada pelo próprio Postgres.
    idle_tx_ms = _int_env(env, "DB_IDLE_IN_TRANSACTION_TIMEOUT", 60, 1) * 1000
    connect_args["options"] = f"-c idle_in_transaction_session_timeout={idle_tx_ms}"
    return {
        "pool_pre_ping": True,  # descarta conexão derrubada pelo banco ou pela rede antes de entregá-la
        "pool_size": _int_env(env, "DB_POOL_SIZE", 5, 1),
        "max_overflow": _int_env(env, "DB_MAX_OVERFLOW", 5),
        "pool_timeout": _int_env(env, "DB_POOL_TIMEOUT", 10, 1),  # espera por conexão livre antes de responder 503
        "pool_recycle": _int_env(env, "DB_POOL_RECYCLE", 1800, 1),
        "pool_use_lifo": True,  # reusa as conexões mais recentes; as excedentes ficam paradas e saem pelo recycle
        "connect_args": connect_args,
    }


def request_limits(url: str, env=os.environ) -> tuple[int, int]:
    """(requisições simultâneas usando o banco, segundos de espera por uma vaga) neste processo.

    A vaga é igual à capacidade do pool: quem entra sempre consegue conexão. Sem esse limite, as threads do FastAPI
    ficam todas esperando conexão enquanto as requisições que já têm conexão esperam thread para continuar (trava).
    """
    wait = _int_env(env, "DB_POOL_TIMEOUT", 10, 1)
    if not url.startswith("postgresql"):
        return 15, wait  # capacidade padrão do pool do SQLAlchemy (5 + 10)
    return _int_env(env, "DB_POOL_SIZE", 5, 1) + _int_env(env, "DB_MAX_OVERFLOW", 5), wait


# Pilar 1: a URL (com a senha do banco) vem do ambiente, nunca do código.
engine = create_engine(os.environ["DATABASE_URL"], **engine_options(os.environ["DATABASE_URL"]))
DB_SLOTS, DB_WAIT = request_limits(os.environ["DATABASE_URL"])
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True)
    password_hash: Mapped[str]  # Argon2id
    role: Mapped[str] = mapped_column(String(16))  # viewer | operator | admin
    totp_secret: Mapped[str | None]  # cifrado com Fernet (pilar 3), nunca em texto claro
    last_totp_step: Mapped[int] = mapped_column(default=0)  # anti-replay do código TOTP
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[int] = mapped_column(default=0)  # epoch em segundos
    # Pilar 5: sobe a cada logout, troca de senha ou desativação; tokens emitidos antes deixam de valer na hora.
    token_version: Mapped[int] = mapped_column(default=0)
    active: Mapped[bool] = mapped_column(default=True)  # desativado não entra; nunca se apaga usuário (auditoria)


class AuditLog(Base):
    """Pilar 6: trilha de eventos de segurança. Só se insere; nenhuma rota altera ou apaga linhas."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    event: Mapped[str] = mapped_column(String(32), index=True)
    username: Mapped[str | None] = mapped_column(String(32))
    ip: Mapped[str | None] = mapped_column(String(45))
    detail: Mapped[str | None] = mapped_column(String(200))  # nunca senha, token ou código TOTP


class Topology(Base):
    """Topologia salva. `data` é o JSON já validado pelo modelo estrito (app.models.Config); nenhum segredo cabe nele."""
    __tablename__ = "topologies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63), unique=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TopologyVersion(Base):
    """Cópia inteira de cada versão gravada, para abrir, comparar e restaurar."""
    __tablename__ = "topology_versions"
    __table_args__ = (UniqueConstraint("topology_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    topology_id: Mapped[int] = mapped_column(ForeignKey("topologies.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)
    saved_by: Mapped[str] = mapped_column(String(32))
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Device(Base):
    """Equipamento monitorado: inventário e estado atual. Nenhuma credencial vive aqui (pilar 1)."""
    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63), unique=True)
    # shortcut: "sem driver" é gravado como "" porque bancos antigos têm vendor NOT NULL e o SQLite não relaxa coluna;
    # a API expõe como null (telemetry.device_dict). Trocar por nulo de verdade se um dia houver migração com Alembic.
    vendor: Mapped[str] = mapped_column(String(16))
    ip: Mapped[str | None] = mapped_column(String(15), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="outro")
    model: Mapped[str] = mapped_column(String(64), default="")
    site: Mapped[str] = mapped_column(String(64), default="")
    floor: Mapped[str] = mapped_column(String(16), default="")
    check_port: Mapped[int] = mapped_column(Integer, default=22)
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False)
    # Estado atual, escrito pelo monitor (app/monitor.py).
    status: Mapped[str] = mapped_column(String(16), default="unchecked")
    status_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    loss_percent: Mapped[float | None] = mapped_column(Float, nullable=True)


class DeviceEvent(Base):
    """Histórico de falhas: uma linha por MUDANÇA de estado (não por rodada). Não se altera depois de gravado."""
    __tablename__ = "device_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    device: Mapped[str] = mapped_column(String(63), index=True)
    from_status: Mapped[str] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False)
    detail: Mapped[str] = mapped_column(String(128))


class Metric(Base):
    """Amostra de telemetria. `source` diz de onde veio ("simulated" nunca se confunde com dado real)."""
    __tablename__ = "metrics"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    device: Mapped[str] = mapped_column(String(63), index=True)
    metric: Mapped[str] = mapped_column(String(32))
    value: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))
    # Retenção: cada coleta apaga o que passou de TELEMETRY_RETENTION_DAYS (padrão 30), ver telemetry.collect().


# Pilar 6: o audit_log é só de inserção. Gatilho no banco recusa UPDATE e DELETE mesmo vindo da própria aplicação.
# ponytail: um DBA ainda pode derrubar o gatilho ou usar TRUNCATE; para isso, exporte o log (AUDIT_LOG_FILE/AUDIT_SYSLOG)
# e, em produção, tire do usuário da aplicação o direito de DDL (REVOKE) além de UPDATE/DELETE.
_GUARD = {
    "sqlite": [
        "CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log "
        "BEGIN SELECT RAISE(ABORT, 'audit_log e somente insercao'); END",
        "CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log "
        "BEGIN SELECT RAISE(ABORT, 'audit_log e somente insercao'); END",
    ],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION audit_log_guard() RETURNS trigger AS $$ "
        "BEGIN RAISE EXCEPTION 'audit_log e somente insercao'; END; $$ LANGUAGE plpgsql",
        "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
        "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_guard()",
    ],
}


# Colunas acrescentadas depois da primeira versão. create_all não altera tabela existente, então um banco antigo
# (ex.: netconfig.db criado pelo iniciar.py) recebe só as colunas que faltam. Valores fixos, sem entrada do usuário.
_NEW_COLUMNS = {
    "users": {
        "token_version": "INTEGER NOT NULL DEFAULT 0",
        "active": "BOOLEAN NOT NULL DEFAULT TRUE",
    },
    "devices": {
        "ip": "VARCHAR(15)",
        "kind": "VARCHAR(16) NOT NULL DEFAULT 'outro'",
        "model": "VARCHAR(64) NOT NULL DEFAULT ''",
        "site": "VARCHAR(64) NOT NULL DEFAULT ''",
        "floor": "VARCHAR(16) NOT NULL DEFAULT ''",
        "check_port": "INTEGER NOT NULL DEFAULT 22",
        "maintenance": "BOOLEAN NOT NULL DEFAULT FALSE",
        "status": "VARCHAR(16) NOT NULL DEFAULT 'unchecked'",
        "status_since": "TIMESTAMP WITH TIME ZONE",
        "last_check": "TIMESTAMP WITH TIME ZONE",
        "latency_ms": "DOUBLE PRECISION",
        "loss_percent": "DOUBLE PRECISION",
    },
}


def add_new_columns(eng) -> None:
    """Acrescenta as colunas de _NEW_COLUMNS que faltam nas tabelas que já existem."""
    with eng.begin() as c:
        tables = set(inspect(c).get_table_names())
        for table, cols in _NEW_COLUMNS.items():
            if table not in tables:
                continue
            have = {col["name"] for col in inspect(c).get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    c.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db():
    """Cria tabelas novas, acrescenta colunas novas e (re)instala a proteção do audit_log. Idempotente. Sem Alembic."""
    Base.metadata.create_all(engine)
    add_new_columns(engine)
    with engine.begin() as c:
        for stmt in _GUARD.get(engine.dialect.name, []):
            c.execute(text(stmt))


class FirewallEvent(Base):
    __tablename__ = "firewall_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    received: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    firewall: Mapped[str] = mapped_column(String(45), index=True)
    interface: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(5))
    src: Mapped[str] = mapped_column(String(45), index=True)
    dst: Mapped[str] = mapped_column(String(45), index=True)
    sport: Mapped[int | None] = mapped_column(Integer)
    dport: Mapped[int | None] = mapped_column(Integer)
    protocol: Mapped[int] = mapped_column(Integer)
    tracker: Mapped[str] = mapped_column(String(32))
