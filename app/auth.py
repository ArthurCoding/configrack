"""Pilar 5: autenticação (senha Argon2 + TOTP) e autorização por perfil (RBAC).

Sessão = JWT curto em cookie httpOnly + SameSite=Strict (JS da página nunca lê o token).
O perfil é lido do banco a cada requisição, então desativar/rebaixar um usuário vale na hora.
Revogação: o token carrega `tv` (token_version do usuário). Logout, troca de senha e desativação sobem a versão,
e todo token emitido antes passa a ser recusado.
"""
import hmac
import os
import re
import time

import anyio
import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import TimeoutError as PoolTimeout

from .audit import audit, ip_of
from .db import DB_SLOTS, DB_WAIT, Session, User
from .models import USER, Strict
from .ratelimit import LOGIN_PER_MIN, check


def _env(name: str) -> str:
    v = os.environ.get(name)
    if not v:  # Pilar 1: sem segredo no ambiente, a aplicação não sobe
        raise RuntimeError(f"Variável de ambiente obrigatória ausente: {name}")
    return v


JWT_SECRET = _env("JWT_SECRET")
if len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET precisa ter pelo menos 32 caracteres")
FERNET = Fernet(_env("TOTP_ENC_KEY"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").lower() != "false"  # false só em dev local via http

TOKEN_TTL = 30 * 60
MAX_FAILS = 5
LOCK_SECONDS = 15 * 60
RANK = {"viewer": 1, "operator": 2, "admin": 3}

ph = PasswordHasher()
_DUMMY = ph.hash("hash-para-igualar-o-tempo-quando-o-usuario-nao-existe")
DENIED = HTTPException(401, "Credenciais inválidas")  # mesma resposta para qualquer falha: sem enumerar usuários
USERNAME = re.compile(USER)


def check_password_policy(password: str) -> None:
    if len(password) < 12:
        raise ValueError("a senha precisa ter pelo menos 12 caracteres")
    if len(password) > 128:
        raise ValueError("a senha pode ter no máximo 128 caracteres")


class Login(Strict):
    username: str = Field(pattern=USER.pattern)
    password: str = Field(min_length=1, max_length=128)
    totp: str | None = Field(default=None, pattern=r"^\d{6}$")


# Criados na primeira requisição, já dentro do event loop do servidor.
_slots = None  # vagas = capacidade do pool (db.request_limits)
_release = None  # threads só para devolver conexões, para o fechamento nunca esperar atrás das requisições


async def get_db():
    global _slots, _release
    if _slots is None:
        _slots, _release = anyio.Semaphore(DB_SLOTS), anyio.CapacityLimiter(8)
    try:
        with anyio.fail_after(DB_WAIT):
            await _slots.acquire()  # espera sem ocupar thread; esgotado o prazo, main.py responde 503
    except TimeoutError:
        raise PoolTimeout(f"nenhuma vaga de banco em {DB_WAIT}s") from None
    s = None
    try:
        s = Session()  # não conecta ainda; a conexão sai do pool na primeira consulta
        try:
            yield s
        finally:
            if not s.info.get("released"):  # release_db já fechou e devolveu a vaga: não devolver duas vezes
                await anyio.to_thread.run_sync(s.close, limiter=_release)  # rollback do que sobrou e devolve ao pool
    finally:
        if s is None or not s.info.get("released"):
            _slots.release()


async def release_db(db) -> None:
    """Libera a sessão e a vaga do pool antes do fim da requisição (idempotente).
    Usado por operações longas (ex.: SNMP) que não devem segurar a conexão durante a espera de rede.
    """
    if getattr(db, "info", {}).get("released"):
        return
    db.info["released"] = True
    try:
        # Fecha a sessão (rollback + devolve conexão ao pool) sem esperar o finally do get_db
        await anyio.to_thread.run_sync(db.close, limiter=_release)
    finally:
        _slots.release()  # mesmo se o fechamento falhar ou a requisição for cancelada: a vaga nunca se perde


def create_user(db, username: str, password: str, role: str, mfa: bool = True,
                by: str = "cli", ip: str | None = "cli") -> str | None:
    """Cria o usuário. Devolve o segredo TOTP em claro (mostrar uma única vez) ou None sem MFA."""
    if not USERNAME.fullmatch(username) or role not in RANK:
        raise ValueError("usuário ou perfil inválido")
    check_password_policy(password)
    if not mfa and role != "viewer":
        raise ValueError("MFA é obrigatório para operator e admin")
    secret = pyotp.random_base32() if mfa else None
    db.add(User(
        username=username, role=role, password_hash=ph.hash(password),
        totp_secret=FERNET.encrypt(secret.encode()).decode() if secret else None,
    ))
    db.commit()
    audit(db, "user_created", username, ip, f"role={role} mfa={mfa} por={by}")
    return secret


def _password_ok(pw_hash: str, password: str) -> bool:
    try:
        return ph.verify(pw_hash, password)
    except VerifyMismatchError:
        return False


def _totp_ok(user: User, code: str | None) -> bool:
    if not code:
        return False
    totp = pyotp.TOTP(FERNET.decrypt(user.totp_secret.encode()).decode())
    now = int(time.time()) // 30
    for step in (now - 1, now, now + 1):  # tolerância de relógio de ±30s
        # step > last_totp_step: o mesmo código não vale duas vezes (replay)
        if step > user.last_totp_step and hmac.compare_digest(totp.at(step * 30), code):
            user.last_totp_step = step
            return True
    return False


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(body: Login, request: Request, resp: Response, db=Depends(get_db)):
    ip = ip_of(request)
    check(db, request, "login", ip or "desconhecido", LOGIN_PER_MIN)  # antes de gastar CPU com Argon2
    user = db.scalar(select(User).where(User.username == body.username))
    now = int(time.time())
    if not user or user.locked_until > now or not user.active:
        _password_ok(_DUMMY, body.password)  # gasta o mesmo tempo
        # o motivo exato só vai para o log interno; quem chama recebe sempre a mesma resposta
        audit(db, "login_fail", body.username, ip, ("conta_desativada" if not user.active else "conta_bloqueada") if user else "usuario_inexistente")
        raise DENIED
    ok = _password_ok(user.password_hash, body.password)
    why = "senha_invalida"
    if ok and user.totp_secret:
        ok = _totp_ok(user, body.totp)
        why = "totp_invalido"
    if not ok:
        user.failed_attempts += 1
        if user.failed_attempts >= MAX_FAILS:
            user.locked_until, user.failed_attempts = now + LOCK_SECONDS, 0
            audit(db, "account_locked", user.username, ip, f"{MAX_FAILS} falhas seguidas")
        audit(db, "login_fail", user.username, ip, why)
        raise DENIED
    user.failed_attempts = 0
    audit(db, "login_ok", user.username, ip)
    db.commit()  # grava last_totp_step e failed_attempts antes de emitir o token
    _issue(resp, user, now)
    return {"role": user.role}


def _issue(resp: Response, user: User, now: int | None = None):
    now = now or int(time.time())
    token = jwt.encode({"sub": user.username, "tv": user.token_version, "exp": now + TOKEN_TTL}, JWT_SECRET, algorithm="HS256")
    resp.set_cookie("session", token, max_age=TOKEN_TTL, httponly=True, samesite="strict", secure=COOKIE_SECURE)


def _user_from_token(session: str | None, db) -> User | None:
    try:
        claims = jwt.decode(session, JWT_SECRET, algorithms=["HS256"])
        sub, tv = claims["sub"], claims["tv"]
    except Exception:  # fail-closed: qualquer problema no token = não autenticado
        return None
    user = db.scalar(select(User).where(User.username == sub))
    if not user or not user.active or user.token_version != tv:  # token revogado ou conta desativada
        return None
    return user


@router.post("/logout")
def logout(request: Request, resp: Response, session: str | None = Cookie(default=None), db=Depends(get_db)):
    user = _user_from_token(session, db)
    if user:  # revoga no servidor: o mesmo token, se copiado, deixa de valer
        user.token_version += 1
        db.commit()
        audit(db, "logout", user.username, ip_of(request))
    resp.delete_cookie("session")
    return {"ok": True}


def current_user(session: str | None = Cookie(default=None), db=Depends(get_db)) -> User:
    user = _user_from_token(session, db)
    if not user:
        raise HTTPException(401, "Não autenticado")
    return user


def require(min_role: str):
    def dep(request: Request, user: User = Depends(current_user), db=Depends(get_db)) -> User:
        if RANK[user.role] < RANK[min_role]:
            audit(db, "access_denied", user.username, ip_of(request), f"{request.method} {request.url.path}")
            raise HTTPException(403, "Sem permissão")
        return user
    return dep


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"username": user.username, "role": user.role}


class PasswordChange(Strict):
    current: str = Field(min_length=1, max_length=128)
    new: str = Field(min_length=1, max_length=128)


@router.post("/password")
def change_password(body: PasswordChange, request: Request, resp: Response,
                    user: User = Depends(current_user), db=Depends(get_db)):
    """Troca a própria senha. Exige a senha atual; derruba as outras sessões e emite um token novo para esta."""
    ip = ip_of(request)
    check(db, request, "password", user.username, LOGIN_PER_MIN, user.username)
    if not _password_ok(user.password_hash, body.current):
        audit(db, "password_change_fail", user.username, ip, "senha_atual_invalida")
        raise HTTPException(400, "Senha atual incorreta")
    try:
        check_password_policy(body.new)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if body.new == body.current:
        raise HTTPException(422, "a nova senha precisa ser diferente da atual")
    user.password_hash = ph.hash(body.new)
    user.token_version += 1
    db.commit()
    audit(db, "password_changed", user.username, ip)
    _issue(resp, user)
    return {"ok": True}
