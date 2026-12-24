"""Pilar 4: toda entrada é validada no servidor (tipo, formato, tamanho) antes de virar script.

Campos que entram no script gerado (nome, hostname, usuário, timezone) só aceitam
um conjunto fechado de caracteres, então não há como injetar comando no CLI do vendor.
"""
import ipaddress
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ZONE = re.compile(r"^[A-Za-z0-9_-]{1,31}$")
NAME = re.compile(r"^[A-Z0-9_]{1,32}$")
HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
USER = re.compile(r"^[a-z][a-z0-9_-]{2,31}$")

Timezone = Literal["America/Fortaleza", "America/Sao_Paulo", "America/Manaus", "UTC"]
Role = Literal["wan", "access", "trunk", "disabled"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # campo desconhecido = 422


class Vlan(Strict):
    id: int = Field(ge=1, le=4094)
    name: str
    subnet: str
    gateway: str
    dhcp: bool = True
    is_mgmt: bool = False
    zone: str | None = None  # só exigido por drivers que usam zonas (ex.: PAN-OS); META["requires"]

    @field_validator("zone")
    @classmethod
    def _zone(cls, v):
        if v is not None and not ZONE.fullmatch(v):
            raise ValueError("zona: letras, números, _ e - (1 a 31 caracteres)")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME.fullmatch(v):
            raise ValueError("nome da VLAN: A-Z, 0-9 e _ (1 a 32 caracteres)")
        return v

    @model_validator(mode="after")
    def _network(self):
        net = ipaddress.ip_network(self.subnet, strict=True)  # strict: 10.0.0.1/24 é rejeitado
        gw = ipaddress.ip_address(self.gateway)
        if net.version != 4 or gw.version != 4:
            raise ValueError("somente IPv4 por enquanto")
        if gw not in net or gw in (net.network_address, net.broadcast_address):
            raise ValueError(f"gateway {gw} inválido para a sub-rede {net}")
        if self.dhcp and net.prefixlen != 24:
            # ponytail: pool DHCP fixo .100-.200, só faz sentido em /24; generalizar se precisar de outras máscaras
            raise ValueError("DHCP suportado apenas em sub-redes /24")
        return self


class Port(Strict):
    number: int = Field(ge=1, le=48)
    role: Role
    access_vlan: int | None = Field(default=None, ge=1, le=4094)
    trunk_vlans: list[int] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def _role(self):
        if self.role == "access" and self.access_vlan is None:
            raise ValueError(f"porta {self.number}: acesso exige access_vlan")
        if any(not 1 <= v <= 4094 for v in self.trunk_vlans):
            raise ValueError(f"porta {self.number}: VLAN de tronco fora de 1-4094")
        return self


class Config(Strict):
    hostname: str
    timezone: Timezone
    admin_user: str
    vlans: list[Vlan] = Field(min_length=1, max_length=64)
    ports: list[Port] = Field(min_length=1, max_length=48)
    # Firewall de filtro: bloqueia o roteamento entre VLANs (a gerência continua alcançando todas; a internet segue
    # liberada). Desligado por padrão para não mudar o comportamento de quem já usa. Só MikroTik e VyOS geram.
    isolate_vlans: bool = False
    # Pilar 1/3: não existe campo de senha. Segredo nunca trafega nem é gerado aqui.

    @field_validator("hostname")
    @classmethod
    def _host(cls, v: str) -> str:
        if not HOST.fullmatch(v):
            raise ValueError("hostname: letras, números e hífen (máx. 63)")
        return v

    @field_validator("admin_user")
    @classmethod
    def _user(cls, v: str) -> str:
        if not USER.fullmatch(v):
            raise ValueError("usuário: minúsculas, números, _ e - (3 a 32), começando por letra")
        return v

    @model_validator(mode="after")
    def _refs(self):
        ids = [v.id for v in self.vlans]
        if len(ids) != len(set(ids)):
            raise ValueError("VLAN ID duplicado")
        nums = [p.number for p in self.ports]
        if len(nums) != len(set(nums)):
            raise ValueError("número de porta duplicado")
        known = set(ids)
        for p in self.ports:
            used = ([p.access_vlan] if p.role == "access" else []) + (p.trunk_vlans if p.role == "trunk" else [])
            missing = sorted(set(used) - known)
            if missing:
                raise ValueError(f"porta {p.number} referencia VLAN inexistente: {missing}")
        return self


def sanity(cfg: Config) -> list[dict]:
    """Checagens semânticas. Qualquer item com level=error bloqueia a geração."""
    out = []

    def add(level, msg):
        out.append({"level": level, "message": msg})

    if not any(p.role == "wan" for p in cfg.ports):
        add("error", "Nenhuma porta WAN definida.")

    nets = [(v, ipaddress.ip_network(v.subnet)) for v in cfg.vlans]
    for i, (a, na) in enumerate(nets):
        for b, nb in nets[i + 1:]:
            if na.overlaps(nb):  # sobreposição real, não só string igual
                add("error", f"Sub-redes sobrepostas: VLAN {a.id} ({na}) e VLAN {b.id} ({nb}).")

    for v in cfg.vlans:
        # os drivers usam o pool fixo .100-.200 (ver Vlan._network); o gateway dentro dele seria entregue a clientes
        if v.dhcp and 100 <= int(v.gateway.rsplit(".", 1)[1]) <= 200:
            add("error", f"VLAN {v.id}: o gateway {v.gateway} está dentro do pool DHCP (.100-.200). Use outro endereço (ex.: .1).")

    if sum(p.role == "wan" for p in cfg.ports) > 1:
        add("warning", "Mais de uma porta WAN: os drivers com WAN (MikroTik, VyOS, Fortinet) usam só a primeira da lista.")

    mgmt = [v for v in cfg.vlans if v.is_mgmt]
    if len(mgmt) > 1:
        add("error", "Mais de uma VLAN marcada como gerência.")
    elif not mgmt:
        add("warning", "Nenhuma VLAN de gerência: acesso Winbox/SSH não será restringido.")
    else:
        m = mgmt[0].id
        if not any((p.role == "access" and p.access_vlan == m) or (p.role == "trunk" and m in p.trunk_vlans) for p in cfg.ports):
            add("error", f"VLAN de gerência {m} não está em nenhuma porta: risco de lockout.")

    if cfg.isolate_vlans and not mgmt:
        add("warning", "Isolamento entre VLANs sem VLAN de gerência: nenhuma VLAN alcançará as outras. Administre pelo console.")

    free = [p.number for p in cfg.ports if p.role == "disabled"]
    if free:
        add("info", f"Portas livres (ficam fora da bridge): {free}")
    return out
