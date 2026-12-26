"""EdgeRouter com portas Ethernet roteadas e VLANs transportadas por tronco."""
from ipaddress import ip_network

from ..models import Config

META = {
    "id": "edgeos", "name": "Ubiquiti EdgeRouter (VIF e DHCP)", "version": "EdgeOS",
    "output": "cli", "tested_on_hardware": False,
    "assumptions": ["Porta N corresponde a eth(N-1). O switch externo entrega as VLANs marcadas.",
                    "Cada VLAN roteada deve estar em exatamente um tronco."],
    "unsupported": ["WAN/NAT, portas de acesso do switch, isolamento e restrição administrativa."],
    "sources": [{"title": "EdgeRouter - Router on a Stick",
                 "url": "https://help.uisp.com/hc/en-us/articles/22591201915031-EdgeRouter-Router-on-a-Stick",
                 "checked": "2026-11-24", "covers": "VIF, endereços e escopos DHCP"}],
}


def generate(cfg: Config) -> str:
    lines = ["# EdgeRouter: interfaces virtuais e DHCP", "# NÃO gerado (configure à parte): " + META["unsupported"][0], "configure"]
    for vlan in cfg.vlans:
        trunks = [p for p in cfg.ports if p.role == "trunk" and vlan.id in p.trunk_vlans]
        if len(trunks) != 1:
            lines.append(f"# VLAN {vlan.id} omitida: exige um único tronco no roteador.")
            continue
        network = ip_network(vlan.subnet)
        lines.append(f"set interfaces ethernet eth{trunks[0].number - 1} vif {vlan.id} address {vlan.gateway}/{network.prefixlen}")
        if vlan.dhcp:
            pool = f"set service dhcp-server shared-network-name vlan{vlan.id} subnet {network}"
            lines.extend([f"{pool} start {network[100]} stop {network[200]}",
                          f"{pool} default-router {vlan.gateway}", f"{pool} dns-server 1.1.1.1"])
    return "\n".join(lines + ["commit", "save", ""])
