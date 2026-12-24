"""Driver Sophos Firewall (SFOS, saída api_xml). Entrada já validada (app.models), então os valores são seguros para interpolar.

A XML API recebe <Set operation="add"> dentro de <Request>, com <Login> (usuário e senha) no próprio envelope.
Por isso o envelope e as credenciais NÃO são gerados: este driver emite só os blocos <Set>, e quem aplica monta o
<Request><Login>...</Login> ... </Request> no momento do deploy (pilar 1: nenhum segredo no payload).

Evidência por elemento (ver META["unverified"]): Name, Zone, VLANID, IPv4Assignment, IPAddress e Netmask vêm dos
rótulos da página oficial Add VLAN; a raiz <VLAN> vem do SDK da Sophos; Interface, Hardware e IPv4Configuration
vêm SÓ de exportações XML postadas na comunidade Sophos (não oficial).
"""
import ipaddress

from ..models import Config

META = {
    "id": "sophos",
    "name": "Sophos Firewall (SFOS)",
    "version": "API XML 19.0 a 21.0 (confirmar a versão alvo)",
    "output": "api_xml",
    "requires": ["zone"],
    "tested_on_hardware": False,
    "assumptions": [
        "porta N do modelo neutro = interface PortN",
        "interface de VLAN sobre a primeira porta de tronco que leva a VLAN; Hardware = <PortN>.<VLANID>",
    ],
    "unsupported": [
        "hostname, timezone, usuário admin (exige senha)",
        "WAN, NAT, DHCP, regras de firewall",
        "portas de acesso (untagged)",
    ],
    "unverified": [
        "elementos <Interface>, <Hardware> e <IPv4Configuration>: só vistos em exportações XML da comunidade Sophos (firmware 18.5), ausentes da doc oficial lida",
        "aninhamento exato dentro de <Set operation=\"add\"> para VLAN: a doc oficial não traz a amostra; segue o padrão oficial do IPHost",
        "a comunidade relata falha de importação quando Name/GatewayName/GatewayAddress estão incorretos; teste em um firewall de laboratório",
    ],
    "sources": [
        {
            "title": "Sophos - API: Add VLAN / Edit VLAN (19.0)",
            "url": "https://docs.sophos.com/nsg/sophos-firewall/19.0/api/configure/network/vlan/operations/AddVLAN&EditVLAN.html",
            "checked": "2026-10-19",
            "covers": "parâmetros Name (até 58), Zone, VLANID 1-4094, IPv4Assignment (Static, PPPoE, DHCP), IPAddress, Netmask, Hardware/Interface",
        },
        {
            "title": "Sophos - API: formato da requisição (21.0)",
            "url": "https://docs.sophos.com/nsg/sophos-firewall/21.0/api/apiContentPage.html",
            "checked": "2026-10-19",
            "covers": "<Request><Login>...</Login><Set operation=\"add\"><Entidade>...</Entidade></Set></Request>; elementos com os nomes dos parâmetros (ex.: IPHost/Name/IPAddress); Login com credenciais",
        },
        {
            "title": "Sophos - sophos-firewall-sdk (SDK publicado pela Sophos)",
            "url": "https://github.com/sophos/sophos-firewall-sdk",
            "checked": "2026-10-19",
            "covers": "tag raiz VLAN; o SDK não tem modelo de criação de VLAN",
        },
        {
            "title": "Sophos Community (NÃO oficial) - Change Port of VLANs via XML e Interface/VLAN Migration via XML",
            "url": "https://community.sophos.com/sophos-xg-firewall/f/discussions/139390/sophos-firewall-change-port-of-vlans-via-xml",
            "checked": "2026-10-19",
            "covers": "exemplos de <VLAN> com Zone, Interface, Hardware, Name, VLANID, IPv4Configuration, IPv4Assignment, IPAddress, Netmask",
        },
    ],
}


def generate(cfg: Config) -> str:
    trunks = [p for p in cfg.ports if p.role == "trunk"]
    L = [
        "<!-- Sophos Firewall - gerado por ConfigRack (XML API) -->",
        f"<!-- Equipamento: {cfg.hostname} -->",
        "<!-- Credenciais NAO estao aqui. Ao aplicar, envolva os blocos em <Request><Login>...</Login> ... </Request> -->",
        "<!-- e envie para https://<ip>:<porta>/webconsole/APIController?reqxml=... (ver doc oficial). -->",
        "<!-- Portas: porta N = PortN. Nao gerado: hostname, timezone, admin, WAN, NAT, DHCP, regras. -->",
        "",
    ]
    for v in cfg.vlans:
        parent = next((p for p in trunks if v.id in p.trunk_vlans), None)
        if not parent:
            L += [f"<!-- AVISO: VLAN {v.id} ({v.name}) nao esta em nenhuma porta de tronco: nao gerada. -->", ""]
            continue
        port = f"Port{parent.number}"
        mask = ipaddress.ip_network(v.subnet).netmask
        L += [
            f"<!-- VLAN {v.id} ({v.name}) -->",
            '<Set operation="add">',
            "  <VLAN>",
            f"    <Name>{v.name}</Name>",
            f"    <Zone>{v.zone}</Zone>",
            f"    <Interface>{port}</Interface>",
            f"    <Hardware>{port}.{v.id}</Hardware>",
            f"    <VLANID>{v.id}</VLANID>",
            "    <IPv4Configuration>Enable</IPv4Configuration>",
            "    <IPv4Assignment>Static</IPv4Assignment>",
            f"    <IPAddress>{v.gateway}</IPAddress>",
            f"    <Netmask>{mask}</Netmask>",
            "  </VLAN>",
            "</Set>",
            "",
        ]
    return "\n".join(L)
