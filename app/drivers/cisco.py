"""Driver Cisco IOS XE para roteador ISR 1000 (ex.: C1111-8P: porta WAN roteada + portas de switch embutidas).

Entrada já validada (app.models), então os valores são seguros para interpolar.
Cada comando foi lido em página oficial da Cisco (META["sources"]); o que apareceu só em resumo ou em outra
plataforma está em META["unverified"]; o que exigiria senha ou um valor inventado não é gerado (META["unsupported"]).
Achado da leitura: ACL nomeada NÃO pode ser aplicada em linha vty ("You cannot apply named ACLs to lines"), por
isso a restrição de gerência usa ACL numerada.
"""
import ipaddress

from ..models import Config

META = {
    "id": "cisco",
    "name": "Cisco IOS XE (ISR 1000)",
    "version": "IOS XE 17",
    "output": "cli",
    "tested_on_hardware": False,
    "assumptions": [
        "a porta WAN vira GigabitEthernet0/0/0 (porta roteada do ISR 1000)",
        "as demais portas, em ordem de número, viram GigabitEthernet0/1/0, 0/1/1... (portas de switch; o C1111-8P tem 8)",
        "nome da VLAN cortado em 20 caracteres (limite do VTP versões 1 e 2)",
        "ACL numerada 10 (gerência) e ACL nomeada CONFIGRACK-NAT: confira se não colidem com ACLs existentes",
    ],
    "unsupported": [
        "admin_user: criar usuário exige senha (username ... secret); crie no console",
        "chaves SSH: crypto key generate rsa exige ip domain-name, um valor que o modelo não tem; gere no equipamento",
    ],
    "restricts_admin_by_source": True,  # access-class com ACL numerada na line vty (usado pelo score)
    "isolates_vlans": True,  # ACL estendida de entrada em cada SVI que não é de gerência (usado pelo score)
    "unverified": [
        "ip address dhcp na interface WAN (cliente DHCP; não lido nas páginas da fonte)",
        "transport input ssh na line vty (lido só em resumo do guia de hardening)",
        "line vty 0 4: a página dá a faixa 0 a 16 e o exemplo com line console 0",
        "shutdown em porta não usada e no shutdown nas interfaces (a página de portas de switch mostra só no shut na SVI)",
        "switchport trunk allowed vlan com lista por vírgula: a página descreve a vírgula em texto, sem exemplo literal",
        "comandos de VLAN e tronco lidos no guia do Catalyst 9300 (IOS XE 17.12); o guia do ISR 1000 mostra só access",
        "isolamento: ACL estendida em SVI lida no guia do Catalyst 9300; no ISR 1000 (roteador) não foi lida página equivalente",
        "isolamento: o guia diz 'ICMP echo-reply cannot be filtered' (Catalyst 9300); se o ISR filtrar, o ping da gerência para outra VLAN não volta",
        "isolamento: a resposta TCP para a gerência passa pela palavra established (flags ACK/RST); não há inspeção de estado (sem ZBFW)",
    ],
    "sources": [
        {
            "title": "Cisco 1000 Series ISR Software Configuration Guide - Configuring Ethernet Switchports",
            "url": "https://www.cisco.com/c/en/us/td/docs/routers/access/isr1100/software/configuration/guide/isr1100-sw-config/configuring_ethernet_switchports.html",
            "checked": "2026-11-23",
            "covers": "vlan N, interface gigabitethernet 0/1/x, switchport mode access, switchport access vlan, interface vlan N + ip address + no shut",
        },
        {
            "title": "Catalyst 9300 VLAN Configuration Guide, IOS XE 17.12 - Configuring VLANs e Configuring VLAN Trunks",
            "url": "https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-12/configuration_guide/vlan/b_1712_vlan_9300_cg/configuring_vlan_trunks.html",
            "checked": "2026-11-23",
            "covers": "vlan N + name (20 caracteres no VTP 1 e 2), switchport mode trunk, switchport trunk allowed vlan (vírgula e hífen, sem espaços), switchport trunk native vlan",
        },
        {
            "title": "Catalyst 9300 Security Configuration Guide, IOS XE 17.12 - Configuring IPv4 ACLs",
            "url": "https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-12/configuration_guide/sec/b_1712_sec_9300_cg/configuring_ipv4_acls.html",
            "checked": "2026-11-23",
            "covers": "access-list N permit origem wildcard (1-99), ip access-list standard NOME + permit, line vty + access-class N in; ACL nomeada não vale em linha; "
                      "ip access-list extended NOME, {deny | permit} protocolo origem wildcard destino wildcard [established], deny implícito no fim, "
                      "ip access-group NOME in em SVI (router ACL: filtra o roteado, não o que é comutado dentro da VLAN); conferido de novo em 2026-11-26",
        },
        {
            "title": "IP Addressing: DHCP Configuration Guide, IOS XE - Configuring the Cisco IOS XE DHCP Server",
            "url": "https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/ipaddr_dhcp/configuration/xe-3s/dhcp-xe-3s-book/config-dhcp-server-xe.html",
            "checked": "2026-11-23",
            "covers": "ip dhcp excluded-address baixo alto, ip dhcp pool, network rede /prefixo, default-router, dns-server (até 8 por linha)",
        },
        {
            "title": "Configure and Verify NAT on Catalyst 9000 Switches (TAC 217419)",
            "url": "https://www.cisco.com/c/en/us/support/docs/switches/catalyst-9300-series-switches/217419-configure-and-verify-nat-on-catalyst-900.html",
            "checked": "2026-11-23",
            "covers": "ip nat inside / ip nat outside, ip access-list standard + permit, ip nat inside source list ACL interface IF overload",
        },
        {
            "title": "System Management Configuration Guide, IOS XE 17 - Network Time Protocol",
            "url": "https://www.cisco.com/c/en/us/td/docs/routers/ios/config/17-x/syst-mgmt/b-system-management/m_bsm-time-calendar-set.html",
            "checked": "2026-11-23",
            "covers": "clock timezone zona horas [minutos] (sigla livre; nomes IANA não aparecem)",
        },
        {
            "title": "Harden IOS Devices (TAC 13608)",
            "url": "https://www.cisco.com/c/en/us/support/docs/ip/access-lists/13608-21.html",
            "checked": "2026-11-23",
            "covers": "no ip http server, no ip http secure-server (literal); transport input ssh e ip ssh version 2 (resumo)",
        },
    ],
}

# Sigla e deslocamento para clock timezone (o IOS XE não aceita nomes IANA). Sem horário de verão no Brasil desde 2019.
TZ = {"America/Fortaleza": ("BRT", -3), "America/Sao_Paulo": ("BRT", -3), "America/Manaus": ("AMT", -4), "UTC": ("UTC", 0)}
WAN_IF = "GigabitEthernet0/0/0"
MGMT_ACL = 10  # numerada: a página diz que ACL nomeada não pode ser aplicada em linha


def _net(subnet: str) -> ipaddress.IPv4Network:
    return ipaddress.ip_network(subnet)


def _ifaces(cfg: Config) -> dict[int, str]:
    lan = sorted(p.number for p in cfg.ports if p.role != "wan")
    names = {n: f"GigabitEthernet0/1/{i}" for i, n in enumerate(lan)}
    names.update({p.number: WAN_IF for p in cfg.ports if p.role == "wan"})
    return names


def _wild(subnet: str) -> str:
    n = _net(subnet)
    return f"{n.network_address} {n.hostmask}"


def _isolation(cfg: Config, mgmt) -> list[str]:
    """ACL estendida de entrada em cada SVI que não é de gerência: a VLAN não alcança as outras VLANs internas.

    A gerência fica sem ACL e alcança todas. A volta das sessões TCP abertas pela gerência passa por `established`;
    a internet continua liberada pelo permit ip any any. O deny implícito do fim da ACL nunca é alcançado.
    """
    if not cfg.isolate_vlans:
        return []
    L = ["", "! --- Isolamento entre VLANs (ACL de entrada em cada SVI que nao e de gerencia) ---",
         "! Nao filtra o que e comutado dentro da mesma VLAN, so o que passa pelo roteamento."]
    for v in cfg.vlans:
        if mgmt and v.id == mgmt.id:
            continue
        name = f"CONFIGRACK-ISO-V{v.id}"
        L.append(f"ip access-list extended {name}")
        if mgmt:
            L.append(f" permit tcp {_wild(v.subnet)} {_wild(mgmt.subnet)} established")
        L += [f" deny ip {_wild(v.subnet)} {_wild(o.subnet)}" for o in cfg.vlans if o.id != v.id]
        L += [" permit ip any any", f"interface Vlan{v.id}", f" ip access-group {name} in"]
    return L


def generate(cfg: Config) -> str:
    mgmt = next((v for v in cfg.vlans if v.is_mgmt), None)
    ifn = _ifaces(cfg)
    zone, hours = TZ[cfg.timezone]
    L = [
        "! Cisco IOS XE (ISR 1000) - gerado por ConfigRack",
        f"! Equipamento: {cfg.hostname}",
        "! Cole em modo de configuracao global (configure terminal).",
        f"! Portas: WAN = {WAN_IF}; demais, em ordem, GigabitEthernet0/1/0 em diante. Confira no seu modelo.",
        "! NAO gerado (ver META): usuario admin e chaves SSH. Crie no console, digitando a senha la:",
        f"!   username {cfg.admin_user} privilege 15 secret <senha>",
        "!   ip domain-name <seu-dominio>  e depois  crypto key generate rsa",
        "",
        f"hostname {cfg.hostname}",
        f"clock timezone {zone} {hours} 0",
        "",
        "! --- Hardening ---",
        "no ip http server",
        "no ip http secure-server",
        "ip ssh version 2",
        "",
        "! --- VLANs ---",
    ]
    for v in cfg.vlans:
        L += [f"vlan {v.id}", f" name {v.name[:20]}"]

    L += ["", "! --- Portas de switch ---"]
    for p in sorted(cfg.ports, key=lambda p: p.number):
        if p.role == "wan":
            continue
        L.append(f"interface {ifn[p.number]}")
        if p.role == "access":
            L += [f" description Acesso V{p.access_vlan}", " switchport mode access", f" switchport access vlan {p.access_vlan}", " no shutdown"]
        elif p.role == "trunk":
            L += [" description Tronco", " switchport mode trunk",
                  f" switchport trunk allowed vlan {','.join(str(v) for v in p.trunk_vlans)}", " no shutdown"]
        else:
            L += [" description Desativada", " shutdown"]

    L += ["", "! --- Interfaces de VLAN (SVI) ---"]
    for v in cfg.vlans:
        n = _net(v.subnet)
        L += [f"interface Vlan{v.id}", f" description {v.name}", f" ip address {v.gateway} {n.netmask}", " ip nat inside", " no shutdown"]

    L += ["", "! --- WAN ---", f"interface {WAN_IF}", " description WAN Internet", " ip address dhcp", " ip nat outside", " no shutdown"]

    dhcp = [v for v in cfg.vlans if v.dhcp]
    if dhcp:
        L += ["", "! --- DHCP (pool .100-.200 em /24: o resto da sub-rede fica excluido) ---"]
    for v in dhcp:
        base = v.gateway.rsplit(".", 1)[0]
        L += [
            f"ip dhcp excluded-address {base}.1 {base}.99",
            f"ip dhcp excluded-address {base}.201 {base}.254",
            f"ip dhcp pool VLAN{v.id}",
            f" network {v.subnet.split('/')[0]} /{_net(v.subnet).prefixlen}",
            f" default-router {v.gateway}",
            " dns-server 1.1.1.1 8.8.8.8",
        ]

    L += ["", "! --- NAT (todas as VLANs saem pela WAN) ---", "ip access-list standard CONFIGRACK-NAT"]
    L += [f" permit {_net(v.subnet).network_address} {_net(v.subnet).hostmask}" for v in cfg.vlans]
    L.append(f"ip nat inside source list CONFIGRACK-NAT interface {WAN_IF} overload")

    L += _isolation(cfg, mgmt)

    if mgmt:
        n = _net(mgmt.subnet)
        L += [
            "",
            "! --- Acesso administrativo so pela sub-rede de gerencia ---",
            "! ATENCAO: aplique a partir da VLAN de gerencia ou do console, senao voce perde o acesso remoto.",
            f"access-list {MGMT_ACL} permit {n.network_address} {n.hostmask}",
            "line vty 0 4",
            f" access-class {MGMT_ACL} in",
            " transport input ssh",
        ]
    L += ["", "end", "! Confira e grave: show running-config  e depois  copy running-config startup-config", ""]
    return "\n".join(L)
