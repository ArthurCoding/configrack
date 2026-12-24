"""Driver MikroTik RouterOS v7. Entrada já validada (app.models), então os valores são seguros para interpolar.

Ordem e propriedades de VLAN filtering conforme a documentação oficial (Bridge VLAN Table):
cria a bridge sem filtrar, monta portas e tabela e só no fim ativa vlan-filtering; frame-types só tem
efeito com ingress-filtering=yes; a própria bridge entra como membro tagged (porta da CPU).
"""
import ipaddress

from ..models import Config

META = {
    "id": "mikrotik",
    "name": "MikroTik RouterOS",
    "version": "v7",
    "output": "cli",
    "tested_on_hardware": False,
    "assumptions": ["porta N do modelo neutro = interface etherN"],
    "unsupported": [],
    "restricts_admin_by_source": True,
    "isolates_vlans": True,  # /ip firewall filter chain=forward com listas de interfaces (usado pelo score)  # /ip service ... address=<sub-rede de gerência> (usado pelo score)
    # Itens gerados cuja sintaxe exata NÃO aparece na doc oficial lida (conferir no equipamento antes de aplicar).
    "unverified": [
        "/ip service set <serviços> disabled=yes (a página lista o estado só como flag X; lista de nomes separada por vírgula não exemplificada)",
        "/ip dhcp-server network dns-server com dois valores (a página exemplifica um)",
        "/ip service set reverse-proxy disabled=yes (a página Reverse Proxy não descreve disabled; aceito no CHR 7.23.8)",
        ":if ([:len [/ip dhcp-client find ...]] = 0) (scripting, fora das páginas lidas; os dois ramos aceitos no CHR 7.23.8)",
    ],
    "sources": [
        {
            "title": "MikroTik Docs - Bridge VLAN Table",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/28606465/Bridge+VLAN+Table",
            "checked": "2026-10-17",
            "covers": "bridge VLAN filtering, pvid, frame-types, ingress-filtering, bridge como membro tagged",
        },
        {
            "title": "MikroTik Docs - IP Services",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/328229/IP+Services",
            "checked": "2026-10-19",
            "covers": "serviços existentes (não é possível criar novos); 'address' aceita lista de prefixos; recomenda desabilitar serviços não usados",
        },
        {
            "title": "MikroTik Docs - DHCP",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/24805500/DHCP",
            "checked": "2026-10-19",
            "covers": "dhcp-server add (name, interface, address-pool, disabled=no), dhcp-server network add (address, gateway, dns-server), dhcp-client add (interface, disabled=no; padrão disabled=yes)",
        },
        {
            "title": "MikroTik Docs - IP Pools",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/129531938/IP+Pools",
            "checked": "2026-10-19",
            "covers": "/ip pool add name= ranges=inicio-fim",
        },
        {
            "title": "MikroTik Docs - NAT",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/3211299/NAT",
            "checked": "2026-10-19",
            "covers": "masquerade em srcnat com out-interface, indicado para IP público dinâmico",
        },
        {
            "title": "MikroTik Docs - Clock",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/40992866/Clock",
            "checked": "2026-10-19",
            "covers": "time-zone-name (diferencia maiúsculas), time-zone-autodetect",
        },
        {
            "title": "MikroTik Docs - User",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/8978504/User",
            "checked": "2026-10-19",
            "covers": "grupos padrão read/write/full; propriedades name, group, password, address",
        },
        {
            "title": "MikroTik Docs - Filter e Building Advanced Firewall",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/48660574/Filter",
            "checked": "2026-11-16",
            "covers": "chain=forward, action=accept/drop, connection-state=established,related,untracked e invalid, "
                      "/interface list add name=, /interface list member add interface= list=",
        },
        {
            "title": "MikroTik Docs - Common Firewall Matchers and Actions",
            "url": "https://help.mikrotik.com/docs/spaces/ROS/pages/250708064/Common+Firewall+Matchers+and+Actions",
            "checked": "2026-11-16",
            "covers": "in-interface, in-interface-list, out-interface-list (sem restrição de cadeia), comment, valor untracked",
        },
    ],
}


LIST = "CONFIGRACK-VLANS"


def _isolation(cfg: Config, mgmt) -> list[str]:
    """Firewall de filtro na cadeia forward. Só usa matchers e ações lidos na documentação oficial (META)."""
    if not cfg.isolate_vlans:
        return []
    L = [
        "# --- Isolamento entre VLANs (firewall de filtro) ---",
        "# As regras entram no FIM da lista. Se o equipamento ja tiver regras de forward (ex.: configuracao padrao),",
        "# confira com /ip firewall filter print que nenhuma regra accept generica fica antes destas.",
        f'/interface list add name={LIST} comment="ConfigRack: VLANs internas"',
    ]
    L += [f"/interface list member add list={LIST} interface=vlan{v.id}" for v in cfg.vlans]
    fw = "/ip firewall filter add chain=forward"
    L += [
        f'{fw} action=accept connection-state=established,related,untracked comment="ConfigRack: conexoes ja estabelecidas"',
        f'{fw} action=drop connection-state=invalid comment="ConfigRack: descarta invalidos"',
    ]
    if mgmt:
        L.append(f'{fw} action=accept in-interface=vlan{mgmt.id} out-interface-list={LIST} comment="ConfigRack: gerencia alcanca todas as VLANs"')
    L += [f'{fw} action=drop in-interface-list={LIST} out-interface-list={LIST} comment="ConfigRack: isolamento entre VLANs"', ""]
    return L


def generate(cfg: Config) -> str:
    mgmt = next((v for v in cfg.vlans if v.is_mgmt), None)
    wan = next((p for p in cfg.ports if p.role == "wan"), None)
    access = [p for p in cfg.ports if p.role == "access"]
    trunks = [p for p in cfg.ports if p.role == "trunk"]
    L = []

    L += [
        "# MikroTik RouterOS v7 - gerado por ConfigRack",
        f"# Equipamento: {cfg.hostname}",
        "# Referencia (VLAN filtering): MikroTik Docs - Bridge VLAN Table",
        "# ATENCAO: aplique a partir da VLAN de gerencia ou do console. As restricoes de servico abaixo",
        "# bloqueiam Winbox/SSH fora da sub-rede de gerencia.",
        "",
        f'/system identity set name="{cfg.hostname}"',
        f'/system clock set time-zone-autodetect=no time-zone-name="{cfg.timezone}"',
        "",
        "# --- Hardening ---",
        "# Este script NAO cria usuario nem senha (o RouterOS pede a senha de forma",
        "# interativa e o import aborta). Crie o admin no console, digitando a senha la:",
        f"#   /user add name={cfg.admin_user} group=full",
    ]
    if mgmt:
        L += [
            f'/ip service set winbox address="{mgmt.subnet}"',
            f'/ip service set ssh address="{mgmt.subnet}"',
        ]
    L += [
        "/ip service set api,api-ssl,ftp,telnet,www disabled=yes",
        # reverse-proxy (443) vem ligado no 7.23.8; on-error porque versões anteriores não têm o serviço
        ":do { /ip service set reverse-proxy disabled=yes } on-error={}",
        "",
        "# --- Bridge (VLAN filtering so e ativado no final) ---",
        # A bridge (porta da CPU) so aceita quadros com tag: fecha o acesso sem tag via VLAN 1 padrao.
        '/interface bridge add name=bridge-lan vlan-filtering=no frame-types=admit-only-vlan-tagged '
        'ingress-filtering=yes comment="Bridge Principal"',
        "/interface bridge port",
    ]
    for p in access:
        L.append(f'add bridge=bridge-lan interface=ether{p.number} pvid={p.access_vlan} ingress-filtering=yes '
                 f'frame-types=admit-only-untagged-and-priority-tagged comment="Acesso V{p.access_vlan}"')
    for p in trunks:
        L.append(f'add bridge=bridge-lan interface=ether{p.number} ingress-filtering=yes '
                 f'frame-types=admit-only-vlan-tagged comment="Tronco"')

    L += ["", "/interface bridge vlan"]
    for v in cfg.vlans:
        tagged = ["bridge-lan"] + [f"ether{p.number}" for p in trunks if v.id in p.trunk_vlans]
        untagged = [f"ether{p.number}" for p in access if p.access_vlan == v.id]
        line = f'add bridge=bridge-lan vlan-ids={v.id} tagged={",".join(tagged)}'
        if untagged:
            line += f' untagged={",".join(untagged)}'
        L.append(f'{line} comment="{v.name}"')

    # Nome vlan<ID>: o RouterOS limita nomes de interface a 15 caracteres, nomes longos de VLAN estouravam.
    L += ["", "/interface vlan"]
    for v in cfg.vlans:
        L.append(f'add interface=bridge-lan name=vlan{v.id} vlan-id={v.id} comment="{v.name}"')

    L += ["", "/ip address"]
    for v in cfg.vlans:
        L.append(f'add address={v.gateway}/{ipaddress.ip_network(v.subnet).prefixlen} interface=vlan{v.id} comment="{v.name}"')

    dhcp = [v for v in cfg.vlans if v.dhcp]
    if dhcp:
        L += ["", "# --- DHCP (pool .100-.200 em /24) ---"]
    for v in dhcp:
        base = v.gateway.rsplit(".", 1)[0]
        L += [
            f'/ip pool add name=pool-vlan{v.id} ranges={base}.100-{base}.200',
            f'/ip dhcp-server add name=dhcp-vlan{v.id} interface=vlan{v.id} address-pool=pool-vlan{v.id} disabled=no',
            f'/ip dhcp-server network add address={v.subnet} gateway={v.gateway} dns-server=1.1.1.1,8.8.8.8 comment="{v.name}"',
        ]

    L += [
        "",
        "# --- WAN e NAT ---",
        # O CHR já vem com dhcp-client na ether1; add sem checar aborta o import
        f':if ([:len [/ip dhcp-client find interface=ether{wan.number}]] = 0) do={{ '
        f'/ip dhcp-client add interface=ether{wan.number} comment="WAN Internet" disabled=no }}',
        f'/ip firewall nat add chain=srcnat out-interface=ether{wan.number} action=masquerade comment="NAT Internet"',
        "",
    ] + _isolation(cfg, mgmt) + [
        "# --- Ativa VLAN filtering ---",
        "/interface bridge set bridge-lan vlan-filtering=yes",
        "",
    ]
    return "\n".join(L)
