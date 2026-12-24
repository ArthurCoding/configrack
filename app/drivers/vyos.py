"""Driver VyOS (ramo rolling). Entrada já validada (app.models), então os valores são seguros para interpolar.

Cada comando abaixo foi conferido no código (vyos-1x, interface-definitions) e na documentação oficial
(vyos-documentation); o que não foi conferido NÃO é gerado e está listado em META["unsupported"].

Conferido:
- hostname, timezone (nomes IANA), SSH listen-address, vif/endereço/descrição, bridge com VLAN
  (enable-vlan, native-vlan, allowed-vlan, vif na bridge), NAT source masquerade, servidor DHCP
  (subnet-id, default-router, name-server múltiplo, range start/stop), commit e save.

Testado em VM (VyOS 2026.03, VMware, 2026-11-15): o script colado no modo de configuração passou sem erro.
Achados que mudaram o driver: o shell interativo do VyOS consome o caractere "?" (abre a ajuda), por isso
nenhuma linha gerada usa "?"; e a rota padrão da WAN em DHCP não ficou instalada após o primeiro commit
(o commit regravou a configuração do FRR logo depois do hook do DHCP), por isso o script orienta conferir a
rota e renovar o DHCP. Detalhes em lab/vyos/resultado-2026-11-15.md.
"""
import ipaddress

from ..models import Config

META = {
    "id": "vyos",
    "name": "VyOS",
    "version": "rolling (código de 2026-10-17)",
    "output": "cli",
    "tested_on_hardware": False,
    "lab": [
        "VM VyOS 2026.03 (VMware Workstation), 2026-11-15: commit e save sem erro; bridge com VLAN, vif, DHCP (oferta conferida), NAT masquerade, fuso e SSH só no IP de gerência conferidos",
        "Comentários '#' são aceitos no modo de configuração; o caractere '?' é consumido pelo shell (não é gerado)",
        "As portas da bridge não ficam com a VLAN 1 (só a própria br0 tem PVID 1)",
        "Rota padrão da WAN por DHCP não ficou instalada após o primeiro commit (2 de 2 tentativas); 'renew dhcp interface' resolveu",
    ],
    "assumptions": ["porta N do modelo neutro = interface eth(N-1); ajuste se o equipamento usar outros nomes"],
    "unsupported": [
        "admin_user: o VyOS exige credencial (senha ou chave pública) ao criar o usuário e o script não carrega segredos; crie no equipamento",
        "restrição de acesso por sub-rede de origem (o SSH só escuta no IP de gerência; a origem não é filtrada)",
    ],
    "isolates_vlans": True,  # firewall ipv4 forward filter com interface-group (usado pelo score)
    "unverified": [
        "isolamento entre VLANs: a documentação não diz se a VLAN da bridge (br0.N) casa como inbound/outbound-interface "
        "no forward filter; conferir em VM antes de usar",
    ],
    "sources": [
        {
            "title": "VyOS Docs - Firewall IPv4, Groups e visão geral (rolling)",
            "url": "https://docs.vyos.io/en/latest/configuration/firewall/ipv4.html",
            "checked": "2026-11-16",
            "covers": "firewall ipv4 forward filter rule N action accept/drop, state established/related/invalid, "
                      "inbound-interface name/group, outbound-interface group, description, default-action (padrão accept); "
                      "firewall group interface-group NOME interface IFACE",
        },
        {
            "title": "VyOS - definições de configuração (repositório vyos-1x, ramo rolling)",
            "url": "https://github.com/vyos/vyos-1x",
            "checked": "2026-10-18",
            "covers": "interface-definitions: vif (VLAN 0-4094), bridge (enable-vlan, native-vlan 1-4094, allowed-vlan), nat source, host-name, time-zone, login, dhcp-server, ssh",
        },
        {
            "title": "VyOS - documentação oficial (repositório vyos-documentation)",
            "url": "https://github.com/vyos/vyos-documentation",
            "checked": "2026-10-18",
            "covers": "cli.md (commit, save, commit-confirm); bridge VLAN-aware; NAT masquerade; dhcp-server; ssh listen-address; time-zone IANA",
        },
    ],
}

BRIDGE = "br0"


def _eth(port: int) -> str:
    return f"eth{port - 1}"


GROUP = "CONFIGRACK-VLANS"


def _isolation(cfg: Config, mgmt) -> list[str]:
    """Firewall de filtro no forward. Sem default-action: a doc diz que o padrão é accept (internet segue liberada)."""
    if not cfg.isolate_vlans:
        return []
    L = ["", "# --- Isolamento entre VLANs (firewall de filtro) ---",
         "# Se ja existirem regras em firewall ipv4 forward filter, confira se os numeros 10 a 40 estao livres."]
    L += [f"set firewall group interface-group {GROUP} interface '{BRIDGE}.{v.id}'" for v in cfg.vlans]
    fw = "set firewall ipv4 forward filter rule"
    L += [
        f"{fw} 10 action 'accept'", f"{fw} 10 state 'established'", f"{fw} 10 state 'related'",
        f"{fw} 10 description 'ConfigRack: conexoes ja estabelecidas'",
        f"{fw} 20 action 'drop'", f"{fw} 20 state 'invalid'", f"{fw} 20 description 'ConfigRack: descarta invalidos'",
    ]
    if mgmt:
        L += [f"{fw} 30 action 'accept'", f"{fw} 30 inbound-interface name '{BRIDGE}.{mgmt.id}'",
              f"{fw} 30 outbound-interface group '{GROUP}'", f"{fw} 30 description 'ConfigRack: gerencia alcanca todas as VLANs'"]
    L += [f"{fw} 40 action 'drop'", f"{fw} 40 inbound-interface group '{GROUP}'",
          f"{fw} 40 outbound-interface group '{GROUP}'", f"{fw} 40 description 'ConfigRack: isolamento entre VLANs'"]
    return L


def generate(cfg: Config) -> str:
    mgmt = next((v for v in cfg.vlans if v.is_mgmt), None)
    wan = next(p for p in cfg.ports if p.role == "wan")  # sanity() já barrou config sem WAN
    access = [p for p in cfg.ports if p.role == "access"]
    trunks = [p for p in cfg.ports if p.role == "trunk"]
    L = [
        "# VyOS (rolling) - gerado por ConfigRack",
        f"# Equipamento: {cfg.hostname}",
        "# Cole no modo de configuracao (prompt #). Portas: porta N = eth(N-1); ajuste se os nomes forem outros.",
        "# Aplicando por acesso remoto: considere commit-confirm <minutos> no lugar de commit (ver documentacao do VyOS).",
        "# Usuario administrador NAO e gerado: o VyOS exige senha ou chave publica e este script nao carrega segredos.",
        "# Crie o usuario no equipamento, de preferencia com chave publica.",
        "",
        f"set system host-name '{cfg.hostname}'",
        f"set system time-zone '{cfg.timezone}'",
    ]
    if mgmt:
        L += [
            "",
            "# SSH passa a escutar apenas no IP de gerencia. Isto NAO filtra a origem: outras VLANs ainda",
            "# alcancam esse IP pelo roteamento. Se voce hoje acessa por outro endereco, nao perca o acesso.",
            f"set service ssh listen-address '{mgmt.gateway}'",
        ]

    L += [
        "",
        "# --- WAN ---",
        f"set interfaces ethernet {_eth(wan.number)} address 'dhcp'",
        f"set interfaces ethernet {_eth(wan.number)} description 'WAN Internet'",
        "",
        "# --- Bridge com VLAN (portas de acesso e tronco) ---",
        f"set interfaces bridge {BRIDGE} description 'Bridge Principal'",
        f"set interfaces bridge {BRIDGE} enable-vlan",
    ]
    for p in access:
        L.append(f"set interfaces bridge {BRIDGE} member interface {_eth(p.number)} native-vlan '{p.access_vlan}'")
    for p in trunks:
        for vid in p.trunk_vlans:
            L.append(f"set interfaces bridge {BRIDGE} member interface {_eth(p.number)} allowed-vlan '{vid}'")

    L += ["", "# --- Interfaces de VLAN (L3) na bridge ---"]
    for v in cfg.vlans:
        prefix = ipaddress.ip_network(v.subnet).prefixlen
        L += [
            f"set interfaces bridge {BRIDGE} vif '{v.id}' address '{v.gateway}/{prefix}'",
            f"set interfaces bridge {BRIDGE} vif '{v.id}' description '{v.name}'",
        ]

    dhcp = [v for v in cfg.vlans if v.dhcp]
    if dhcp:
        L += ["", "# --- DHCP (pool .100-.200 em /24) ---"]
    for v in dhcp:
        base = v.gateway.rsplit(".", 1)[0]
        net = f"set service dhcp-server shared-network-name 'VLAN{v.id}' subnet '{v.subnet}'"
        L += [
            f"{net} subnet-id '{v.id}'",  # obrigatório e único por sub-rede, segundo a documentação
            f"{net} option default-router '{v.gateway}'",
            f"{net} option name-server '1.1.1.1'",
            f"{net} option name-server '8.8.8.8'",
            f"{net} range 0 start '{base}.100'",
            f"{net} range 0 stop '{base}.200'",
        ]

    L += _isolation(cfg, mgmt)
    L += [
        "",
        "# --- NAT ---",
        f"set nat source rule 100 outbound-interface name '{_eth(wan.number)}'",
        "set nat source rule 100 translation address 'masquerade'",
        "",
        "commit",
        "save",
        "",
        "# Depois do commit, confira a rota padrao da WAN: run show ip route 0.0.0.0/0",
        "# No teste em VM (VyOS 2026.03) ela nao apareceu no primeiro commit; resolveu com:",
        f"# run renew dhcp interface {_eth(wan.number)}",
        "",
    ]
    return "\n".join(L)
