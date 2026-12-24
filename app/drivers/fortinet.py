"""Driver Fortinet FortiGate (FortiOS, CLI). Entrada já validada (app.models), então os valores são seguros para interpolar.

Fonte: repositório oficial do provider (fortinetdev/terraform-provider-fortios): nomes de campos, valores
válidos e exemplos de CLI. O site de documentação da Fortinet não é legível pela ferramenta usada.
Os nomes da CLI são os nomes da API do provider (ex.: ip-range, default-gateway, dns-server1).
"""
import ipaddress

from ..models import Config

META = {
    "id": "fortinet",
    "name": "Fortinet FortiGate (FortiOS)",
    "version": "FortiOS 6.0 a 7.6 (faixa coberta pelo provider; confirmar a versão alvo)",
    "output": "cli",
    "tested_on_hardware": False,
    "restricts_admin_by_source": True,  # local-in-policy: HTTPS e SSH negados fora da sub-rede de gerência (score)
    "isolates_vlans": True,  # políticas 50000+ID: VLAN comum negada para as outras, gerência liberada (score)
    "unverified": [
        'local-in-policy com set intf "any": a página oficial descreve intf como nome de interface e não cita "any"; '
        "confirme no equipamento ou troque pelo nome da interface",
        "IDs 50000 a 54094 reservados para as políticas geradas: em VDOM com políticas existentes, revise a precedência",
    ],
    "assumptions": [
        "porta N do modelo neutro = interface portN (varia por modelo)",
        "tudo no VDOM root",
        "interface de VLAN criada sobre a primeira porta de tronco que leva a VLAN",
    ],
    "unsupported": [
        "timezone: o FortiOS usa um número (00 a 86) e a tabela não consta na fonte lida; defina no equipamento",
        "admin_user: criar usuário exige senha; o script não carrega segredos",
        "portas de acesso (untagged): exigem switch/hardware-switch, não conferido",
        "em VDOM existente, revise a precedência e reserve os IDs 50000–54094 para as políticas geradas",
    ],
    "sources": [
        {"title": "FortiOS - local-in-policy", "checked": "2026-11-24",
         "url": "https://docs.fortinet.com/document/fortigate/7.6.6/cli-reference/185227842/config-firewall-local-in-policy",
         "covers": "restrição de origem com srcaddr-negate, serviços, ação e interface"},
        {
            "title": "Fortinet - Terraform Provider for FortiOS (repositório oficial fortinetdev)",
            "url": "https://github.com/fortinetdev/terraform-provider-fortios",
            "checked": "2026-10-18",
            "covers": "system_interface (type vlan, vlanid 1-4094, interface, vdom, mode, ip, allowaccess, role, alias, status), "
                      "system_global hostname, systemdhcp_server, firewall_policy (nat, accept, objetos all/ALL/always), exemplo de CLI de interface",
        }
    ],
}


def _mask(subnet: str) -> str:
    return str(ipaddress.ip_network(subnet).netmask)


def generate(cfg: Config) -> str:
    mgmt = next((v for v in cfg.vlans if v.is_mgmt), None)
    wan = next(p for p in cfg.ports if p.role == "wan")  # sanity() já barrou config sem WAN
    trunks = [p for p in cfg.ports if p.role == "trunk"]
    L = [
        "# Fortinet FortiGate (FortiOS) - gerado por ConfigRack",
        f"# Equipamento: {cfg.hostname}",
        "# Portas: porta N = portN, VDOM root. Confirme os nomes no seu modelo antes de aplicar.",
        "# Políticas IPv4 para VDOM novo. Revise IDs livres e precedência em equipamentos configurados.",
        "# Crie o usuario admin e defina o timezone no equipamento.",
        "",
        "config system global",
        f'    set hostname "{cfg.hostname}"',
        "end",
        "",
        "# --- WAN ---",
        "config system interface",
        f'    edit "port{wan.number}"',
        '        set vdom "root"',
        "        set mode dhcp",
        "        set role wan",
        '        set alias "WAN Internet"',
        "    next",
        "end",
        "",
        "# --- Interfaces de VLAN (sobre a porta de tronco) ---",
        "config system interface",
    ]
    skipped = []
    served = []  # VLANs que ganharam interface
    for v in cfg.vlans:
        parent = next((p for p in trunks if v.id in p.trunk_vlans), None)
        if not parent:
            skipped.append(v)
            continue
        served.append(v)
        ip = f"{v.gateway} {_mask(v.subnet)}"
        L += [
            f'    # {v.name}',  # nome longo da VLAN fica em comentário: limite de tamanho de alias/name não conferido
            f'    edit "vlan{v.id}"',
            '        set vdom "root"',
            '        set type vlan',
            f'        set vlanid {v.id}',
            f'        set interface "port{parent.number}"',
            "        set mode static",
            f'        set ip {ip}',
            "        set role lan",
        ]
        if v.is_mgmt:
            L.append('        set allowaccess ping https')  # só a VLAN de gerência aceita gerência
        L.append("    next")
    L.append("end")
    for v in skipped:
        L.append(f"# AVISO: VLAN {v.id} ({v.name}) nao esta em nenhuma porta de tronco: interface nao gerada.")

    dhcp = [v for v in served if v.dhcp]
    if dhcp:
        L += ["", "# --- DHCP (pool .100-.200 em /24) ---", "config system dhcp server"]
    for v in dhcp:
        base = v.gateway.rsplit(".", 1)[0]
        L += [
            f"    edit {v.id}",
            "        set status enable",
            f'        set interface "vlan{v.id}"',
            f"        set netmask {_mask(v.subnet)}",
            f"        set default-gateway {v.gateway}",
            "        set dns-service specify",
            "        set dns-server1 1.1.1.1",
            "        set dns-server2 8.8.8.8",
            "        config ip-range",
            "            edit 1",
            f"                set start-ip {base}.100",
            f"                set end-ip {base}.200",
            "            next",
            "        end",
            "    next",
        ]
    if dhcp:
        L.append("end")

    L += ["", "# --- Saida para a Internet (NAT) ---", "config firewall policy"]
    for v in served:
        L += [
            f"    edit {v.id}",
            f'        set name "vlan{v.id}-internet"',
            f'        set srcintf "vlan{v.id}"',
            f'        set dstintf "port{wan.number}"',
            '        set srcaddr "all"',
            '        set dstaddr "all"',
            "        set action accept",
            '        set schedule "always"',
            '        set service "ALL"',
            "        set nat enable",
            "    next",
        ]
    if cfg.isolate_vlans:
        for vlan in served:
            peers = " ".join(f'"vlan{v.id}"' for v in served if v.id != vlan.id)
            if peers:
                action = "accept" if vlan.is_mgmt else "deny"
                L.extend([f"    edit {50000 + vlan.id}", f'        set name "NC-ISO-{vlan.id}"',
                          f'        set srcintf "vlan{vlan.id}"', f"        set dstintf {peers}",
                          '        set srcaddr "all"', '        set dstaddr "all"', f"        set action {action}",
                          '        set schedule "always"', '        set service "ALL"', "    next"])
    L += ["end", ""]
    if mgmt in served:
        net = ipaddress.ip_network(mgmt.subnet)
        L.extend(["config firewall address", '    edit "NC-MGMT-NET"',
                  f"        set subnet {net.network_address} {net.netmask}", "    next", "end",
                  "config firewall local-in-policy", "    edit 50000", '        set intf "any"',
                  '        set srcaddr "NC-MGMT-NET"', "        set srcaddr-negate enable",
                  '        set dstaddr "all"', '        set service "HTTPS" "SSH"', '        set schedule "always"',
                  "        set action deny", "    next", "end", ""])
    return "\n".join(L)
