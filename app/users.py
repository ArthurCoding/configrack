"""Gestão de usuários pela interface (pilar 5). Tudo aqui exige perfil admin e fica na trilha de auditoria.

Regras:
- Usuário nunca é apagado: é desativado. Assim a trilha de auditoria continua apontando para alguém conhecido.
- O admin não pode desativar nem rebaixar a si mesmo, e o sistema nunca fica sem nenhum admin ativo (evita lockout).
- Desativar ou mudar o perfil derruba as sessões abertas do usuário (token_version).
- A senha inicial é definida pelo admin e o segredo do autenticador aparece uma única vez, na resposta da criação.
"""
import time
from typing import Literal

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import auth
from .audit import audit, ip_of
from .db import User
from .models import USER, Strict

router = APIRouter(prefix="/users", tags=["users"])
Role = Literal["viewer", "operator", "admin"]


class NewUser(Strict):
    username: str = Field(pattern=USER.pattern)
    password: str = Field(min_length=1, max_length=128)
    role: Role
    mfa: bool = True


class UserPatch(Strict):
    role: Role | None = None
    active: bool | None = None
    unlock: bool | None = None


def _row(u: User) -> dict:
    return {
        "username": u.username, "role": u.role, "active": u.active, "mfa": u.totp_secret is not None,
        "locked": u.locked_until > int(time.time()),
    }


@router.get("")
def list_users(_=Depends(auth.require("admin")), db=Depends(auth.get_db)):
    return [_row(u) for u in db.scalars(select(User).order_by(User.username))]


@router.post("", status_code=201)
def add_user(body: NewUser, request: Request, admin=Depends(auth.require("admin")), db=Depends(auth.get_db)):
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, "Usuário já existe")
    try:
        secret = auth.create_user(db, body.username, body.password, body.role, body.mfa, by=admin.username, ip=ip_of(request))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Usuário já existe")
    out = {"username": body.username, "role": body.role}
    if secret:  # mostrado uma vez; o servidor guarda só a versão cifrada
        out["totp_uri"] = pyotp.TOTP(secret).provisioning_uri(name=body.username, issuer_name="ConfigRack")
        out["totp_secret"] = secret
    return out


def _active_admins(db) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True)))


@router.patch("/{username}")
def change_user(username: str, body: UserPatch, request: Request,
                admin=Depends(auth.require("admin")), db=Depends(auth.get_db)):
    user = db.scalar(select(User).where(User.username == username))
    if not user:
        raise HTTPException(404, "Usuário não encontrado")
    self_change = user.username == admin.username
    changes = []
    if body.role is not None and body.role != user.role:
        if self_change:
            raise HTTPException(422, "Você não pode mudar o próprio perfil")
        if body.role != "admin" and user.role == "admin" and user.active and _active_admins(db) <= 1:
            raise HTTPException(422, "O sistema precisa de pelo menos um admin ativo")
        if body.role != "viewer" and user.totp_secret is None:
            raise HTTPException(422, "Operador e admin exigem MFA; esta conta foi criada sem autenticador")
        changes.append(f"perfil {user.role}->{body.role}")
        user.role = body.role
        user.token_version += 1
    if body.active is not None and body.active != user.active:
        if self_change:
            raise HTTPException(422, "Você não pode desativar a própria conta")
        if not body.active and user.role == "admin" and _active_admins(db) <= 1:
            raise HTTPException(422, "O sistema precisa de pelo menos um admin ativo")
        changes.append("ativado" if body.active else "desativado")
        user.active = body.active
        user.token_version += 1
    if body.unlock:
        user.locked_until, user.failed_attempts = 0, 0
        changes.append("desbloqueado")
    db.commit()
    if changes:
        audit(db, "user_changed", user.username, ip_of(request), f"{', '.join(changes)} por={admin.username}")
    return _row(user)
