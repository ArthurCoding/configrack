"""Huawei AR VRP V200, trecho para VLANIF e portas de acesso de camada 2."""
from ipaddress import ip_network

from ..models import Config

META = {
    "id": "huawei", "name": "Huawei AR (VLANIF e acesso)", "output": "cli",
    "version": "VRP V200R007", "tested_on_hardware": False,
    "assumptions": ["Execute na visão de sistema com as VLANs já criadas.",
                    "Porta N representa GigabitEthernet0/0/N em modo camada 2. Confira a numeração."],
    "unsupported": ["Criação das VLANs, troncos, WAN, NAT, DHCP, SSH e isolamento entre VLANs."],
    "sources": [{"title": "Huawei AR - Checking Whether PBR Is Configured",
                 "url": "https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/en/content/ar/29_edesk_user_cannot_ping_gateway/edesk_user_cannot_ping_gateway_edesk004.html",
                 "checked": "2026-11-24", "covers": "Interface GigabitEthernet, VLAN de acesso, Vlanif, IP e máscara"}],
}


def generate(cfg: Config) -> str:
    lines = ["# Huawei AR: trecho de configuração", "# " + META["assumptions"][0], "# Fora deste trecho: " + META["unsupported"][0]]
    for vlan in cfg.vlans:
        lines.extend([f"interface Vlanif{vlan.id}", f" ip address {vlan.gateway} {ip_network(vlan.subnet).netmask}", "quit"])
    for port in cfg.ports:
        if port.role == "access":
            lines.extend([f"interface GigabitEthernet0/0/{port.number}", " port link-type access",
                          f" port default vlan {port.access_vlan}", "quit"])
    return "\n".join(lines) + "\n"
