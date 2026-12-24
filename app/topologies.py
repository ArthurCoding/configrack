"""Topologias salvas com histórico de versões.

- O corpo passa pelo mesmo modelo estrito da geração (app.models.Config): campo extra (ex.: senha) dá 422 e nada é
  gravado. Não há segredo em topologia.
- Cada gravação sobe a versão, guarda a versão inteira em topology_versions e entra na trilha de auditoria.
- Guarda só as últimas TOPOLOGY_MAX_VERSIONS versões por topologia (padrão 50). Excluir apaga o histórico; a trilha
  de auditoria continua.
- Restaurar uma versão antiga = gravar de novo o conteúdo dela (vira uma versão nova; nada é reescrito).
"""
import json
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from . import auth
from .audit import audit, ip_of
from .db import Topology, TopologyVersion
from .models import Config
from .ratelimit import GENERATE_PER_MIN, check

router = APIRouter(prefix="/topologies", tags=["topologies"])
TOPO_NAME = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$"
MAX_VERSIONS = int(os.environ.get("TOPOLOGY_MAX_VERSIONS", "50"))
Name = Path(pattern=TOPO_NAME)


def _get(db, name: str) -> Topology:
    t = db.scalar(select(Topology).where(Topology.name == name))
    if not t:
        raise HTTPException(404, "Topologia não encontrada")
    return t


def _version(db, t: Topology, n: int) -> TopologyVersion:
    v = db.scalar(select(TopologyVersion).where(TopologyVersion.topology_id == t.id, TopologyVersion.version == n))
    if not v:
        raise HTTPException(404, f"Versão {n} não encontrada (pode ter saído do limite de {MAX_VERSIONS} versões)")
    return v


@router.get("")
def list_topologies(_=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    return [{"name": t.name, "version": t.version, "updated_by": t.updated_by, "updated_at": t.updated_at.isoformat()}
            for t in db.scalars(select(Topology).order_by(Topology.name))]


@router.get("/{name}")
def get_topology(name: str = Name, _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    t = _get(db, name)
    return {"name": t.name, "version": t.version, "updated_by": t.updated_by, "updated_at": t.updated_at.isoformat(),
            "config": json.loads(t.data)}


def _current(db, name: str):
    return db.scalar(select(Topology).where(Topology.name == name).with_for_update())


@router.put("/{name}")
def save_topology(cfg: Config, request: Request, name: str = Name,
                  user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    check(db, request, "topology_save", user.username, GENERATE_PER_MIN, user.username)
    data = cfg.model_dump_json(exclude_none=True)
    now = datetime.now(timezone.utc)
    t = _current(db, name)
    if t and json.loads(t.data) == json.loads(data):
        return {"name": name, "version": t.version, "changed": False}  # nada mudou: não cria versão vazia
    if not t:
        t = Topology(name=name, version=0, data=data, updated_by=user.username, updated_at=now)
        db.add(t)
        try:
            db.flush()
        except IntegrityError:  # mesmo nome criado por outra requisição entre a leitura e a gravação (BUG-005)
            db.rollback()
            raise HTTPException(409, "Esta topologia foi salva por outra pessoa agora. Abra a versão atual e salve de novo.") from None
    t.version += 1
    t.data, t.updated_by, t.updated_at = data, user.username, now
    db.add(TopologyVersion(topology_id=t.id, version=t.version, data=data, saved_by=user.username, saved_at=now))
    db.execute(delete(TopologyVersion).where(TopologyVersion.topology_id == t.id,
                                             TopologyVersion.version <= t.version - MAX_VERSIONS))
    try:
        db.commit()
    except IntegrityError:  # outra pessoa salvou o mesmo nome/versão ao mesmo tempo (BUG-005)
        db.rollback()
        raise HTTPException(409, "Esta topologia foi salva por outra pessoa agora. Abra a versão atual e salve de novo.") from None
    audit(db, "topology_saved", user.username, ip_of(request), f"{name} v{t.version}")
    return {"name": name, "version": t.version, "changed": True}


@router.delete("/{name}")
def delete_topology(request: Request, name: str = Name,
                    user=Depends(auth.require("admin")), db=Depends(auth.get_db)):
    t = _get(db, name)
    last = t.version
    db.execute(delete(TopologyVersion).where(TopologyVersion.topology_id == t.id))
    db.delete(t)
    db.commit()
    audit(db, "topology_deleted", user.username, ip_of(request), f"{name} (última versão v{last})")
    return {"ok": True}


@router.get("/{name}/versions")
def list_versions(name: str = Name, _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    t = _get(db, name)
    rows = db.scalars(select(TopologyVersion).where(TopologyVersion.topology_id == t.id)
                      .order_by(TopologyVersion.version.desc()))
    return [{"version": v.version, "saved_by": v.saved_by, "saved_at": v.saved_at.isoformat()} for v in rows]


@router.get("/{name}/versions/{n}")
def get_version(n: int, name: str = Name, _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    v = _version(db, _get(db, name), n)
    return {"version": v.version, "saved_by": v.saved_by, "saved_at": v.saved_at.isoformat(), "config": json.loads(v.data)}


@router.get("/{name}/diff")
def diff_versions(name: str = Name, a: int = Query(alias="from"), b: int = Query(alias="to"),
                  _=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    t = _get(db, name)
    old, new = json.loads(_version(db, t, a).data), json.loads(_version(db, t, b).data)
    return {"from": a, "to": b, "changes": diff(old, new)}


# ---------- comparação em português ----------
_VLAN_FIELDS = {"name": "nome", "subnet": "sub-rede", "gateway": "gateway", "dhcp": "DHCP", "is_mgmt": "gerência", "zone": "zona"}
_PORT_ROLES = {"wan": "WAN", "access": "acesso", "trunk": "tronco", "disabled": "desativada"}


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "sim" if v else "não"
    if isinstance(v, list):
        return ", ".join(map(str, v)) or "nenhuma"
    return "vazio" if v in (None, "") else str(v)


def _port(p: dict) -> str:
    role = _PORT_ROLES.get(p["role"], p["role"])
    if p["role"] == "access":
        return f"{role} na VLAN {p.get('access_vlan')}"
    if p["role"] == "trunk":
        return f"{role} com VLANs {_fmt(p.get('trunk_vlans', []))}"
    return role


def diff(old: dict, new: dict) -> list[str]:
    """Lista de mudanças legíveis: equipamento, VLANs (por id) e portas (por número)."""
    out = []
    for key, label in (("hostname", "Hostname"), ("timezone", "Fuso horário"), ("admin_user", "Usuário administrador")):
        if old.get(key) != new.get(key):
            out.append(f"{label}: {_fmt(old.get(key))} → {_fmt(new.get(key))}")
    if bool(old.get("isolate_vlans")) != bool(new.get("isolate_vlans")):  # versões antigas não têm o campo: não
        out.append(f"Isolamento entre VLANs: {_fmt(bool(old.get('isolate_vlans')))} → {_fmt(bool(new.get('isolate_vlans')))}")
    ov, nv = ({v["id"]: v for v in c["vlans"]} for c in (old, new))
    for vid in sorted(ov.keys() - nv.keys()):
        out.append(f"VLAN {vid} ({ov[vid]['name']}) removida")
    for vid in sorted(nv.keys() - ov.keys()):
        out.append(f"VLAN {vid} ({nv[vid]['name']}) adicionada: {nv[vid]['subnet']}, gateway {nv[vid]['gateway']}")
    for vid in sorted(ov.keys() & nv.keys()):
        for key, label in _VLAN_FIELDS.items():
            a, b = ov[vid].get(key, False if key in ("dhcp", "is_mgmt") else None), nv[vid].get(key, False if key in ("dhcp", "is_mgmt") else None)
            if a != b:
                out.append(f"VLAN {vid}: {label} {_fmt(a)} → {_fmt(b)}")
    op, np_ = ({p["number"]: p for p in c["ports"]} for c in (old, new))
    for n in sorted(op.keys() - np_.keys()):
        out.append(f"Porta {n} removida (era {_port(op[n])})")
    for n in sorted(np_.keys() - op.keys()):
        out.append(f"Porta {n} adicionada: {_port(np_[n])}")
    for n in sorted(op.keys() & np_.keys()):
        if _port(op[n]) != _port(np_[n]):
            out.append(f"Porta {n}: {_port(op[n])} → {_port(np_[n])}")
    return out

