"""Driver Palo Alto PAN-OS (saída api_xml). Entrada já validada (app.models), então os valores são seguros para interpolar.

Fonte: SDK oficial PaloAltoNetworks/pan-os-python (caminhos XML e campos) e a documentação oficial 11.1
(subinterface L3, configure/validate/commit). Cada item gerado é uma chamada `set` da XML API (xpath + element),
exatamente como o SDK aplica (xapi.set). A chave de API NUNCA entra na saída: informe-a só no momento de aplicar.
"""
import ipaddress
from collections import defaultdict

from ..models import Config

META = {
    "id": "paloalto",
    "name": "Palo Alto PAN-OS",
    "version": "PAN-OS (SDK com controle por versão; confirmar a versão alvo, doc consultada: 11.1)",
    "output": "api_xml",
    "requires": ["zone"],
    "tested_on_hardware": False,
    "assumptions": [
        "porta N do modelo neutro = ethernet1/N",
        "vsys1 e virtual router 'default'",
        "subinterface sobre a primeira porta de tronco que leva a VLAN; nome <porta>.<tag>, tag = id da VLAN",
        "a porta de tronco já existe como interface layer3 no equipamento",
    ],
    "unsupported": [
        "hostname, timezone, usuário admin (exige senha)",
        "WAN, NAT, DHCP e políticas de segurança (sintaxe não conferida na fonte lida)",
        "perfil de gerência na subinterface (depende de perfil existente)",
        "portas de acesso (untagged)",
    ],
    "sources": [
        {
            "title": "Palo Alto Networks - pan-os-python (SDK oficial)",
            "url": "https://github.com/PaloAltoNetworks/pan-os-python",
            "checked": "2026-10-18",
            "covers": "caminhos XML: layer3 subinterface (tag, ip), zone (network/layer3 member), virtual-router (interface member), import de interface no vsys; xapi.set",
        },
        {
            "title": "PAN-OS 11.1 - Layer 3 Subinterface (ajuda da interface web)",
            "url": "https://origin-docs.paloaltonetworks.com/pan-os/11-1/pan-os-web-interface-help/network/network-interfaces/layer-3-subinterface",
            "checked": "2026-10-17",
            "covers": "sufixo 1 a 9999, tag VLAN 1 a 4094, zona e virtual router por subinterface",
        },
        {
            "title": "PAN-OS CLI Quick Start - Commit Configuration Changes",
            "url": "https://docs.paloaltonetworks.com/ngfw/pan-os-cli-quick-start/use-the-cli/commit-configuration-changes",
            "checked": "2026-10-17",
            "covers": "validate full antes do commit; candidate configuration",
        },
    ],
}

DEV = "/config/devices/entry[@name='localhost.localdomain']"
VSYS = DEV + "/vsys/entry[@name='vsys1']"
VR = DEV + "/network/virtual-router/entry[@name='default']"


def generate(cfg: Config) -> str:
    trunks = [p for p in cfg.ports if p.role == "trunk"]
    L = [
        "# Palo Alto PAN-OS - gerado por ConfigRack (XML API: type=config action=set)",
        f"# Equipamento: {cfg.hostname}",
        "# Cada bloco = uma chamada set (xpath + element). A chave de API nao esta aqui: informe ao aplicar.",
        "# Aplique na candidate configuration, depois: validate full e so entao commit (ordem da doc oficial).",
        "# Portas: porta N = ethernet1/N, vsys1, virtual router 'default'. Nao gerado: hostname, timezone, admin, WAN, NAT, DHCP, politicas.",
        "",
    ]
    names, zones, skipped = [], defaultdict(list), []
    for v in cfg.vlans:
        parent = next((p for p in trunks if v.id in p.trunk_vlans), None)
        if not parent:
            skipped.append(v)
            continue
        base = f"ethernet1/{parent.number}"
        sub = f"{base}.{v.id}"
        names.append(sub)
        zones[v.zone].append(sub)
        prefix = ipaddress.ip_network(v.subnet).prefixlen
        L += [
            f"# Subinterface {sub} - VLAN {v.id} ({v.name})",
            f"xpath={DEV}/network/interface/ethernet/entry[@name='{base}']/layer3/units/entry[@name='{sub}']",
            f'element=<tag>{v.id}</tag><ip><entry name="{v.gateway}/{prefix}"/></ip>',
            "",
        ]
    for z, members in zones.items():
        m = "".join(f"<member>{x}</member>" for x in members)
        L += [
            f"# Zona {z}",
            f"xpath={VSYS}/zone/entry[@name='{z}']",
            f"element=<network><layer3>{m}</layer3></network>",
            "",
        ]
    if names:
        m = "".join(f"<member>{x}</member>" for x in names)
        L += [
            "# Virtual router default",
            f"xpath={VR}",
            f"element=<interface>{m}</interface>",
            "",
            "# Importa as interfaces no vsys1",
            f"xpath={VSYS}/import/network/interface",
            f"element={m}",
            "",
        ]
    for v in skipped:
        L.append(f"# AVISO: VLAN {v.id} ({v.name}) nao esta em nenhuma porta de tronco: subinterface nao gerada.")
    return "\n".join(L) + "\n"
