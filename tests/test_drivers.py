import copy
import pytest

from test_core import BASE

from app.drivers import DRIVERS


def with_zones(body):
    b = copy.deepcopy(body)
    for v in b["vlans"]:
        v["zone"] = "LAN" if v["id"] != 30 else "GUEST"
    return b


def test_every_driver_declares_official_sources():
    for d in DRIVERS.values():
        m = d.META
        assert m["output"] in {"cli", "api_xml"}
        assert isinstance(m["tested_on_hardware"], bool) and isinstance(m["assumptions"], list)
        assert isinstance(m["unsupported"], list) and isinstance(m.get("unverified", []), list)
        assert m["sources"], f"{m['id']}: driver sem fonte oficial"
        for s in m["sources"]:
            assert s["url"].startswith("https://") and s["checked"] and s["covers"]


def test_vendors_endpoint_and_unknown_vendor(client):
    assert {"mikrotik", "vyos", "fortinet", "paloalto", "sophos"} <= {v["id"] for v in client.get("/vendors").json()}
    assert client.post("/generate/ciscoxyz", json=BASE).status_code == 404


def test_edgeos_tags_and_dhcp(client):
    body = copy.deepcopy(BASE)
    body["ports"][-1]["trunk_vlans"].remove(20)
    result = client.post("/generate/edgeos", json=body)
    assert result.status_code == 200
    assert "eth4 vif 10 address 192.168.10.1/24" in result.text
    assert "start 192.168.10.100 stop 192.168.10.200" in result.text
    assert "VLAN 20 omitida" in result.text and "eth4 vif 20" not in result.text
    assert "# NÃO gerado" in result.text  # quem lê o script precisa saber que WAN/NAT e isolamento ficaram de fora


def test_every_driver_blocks_invalid_config_and_has_no_secrets(client):
    bad = copy.deepcopy(BASE)
    bad["vlans"][1].update(subnet="192.168.10.128/25", gateway="192.168.10.129", dhcp=False)  # sobreposta
    for vendor in DRIVERS:
        assert client.post(f"/generate/{vendor}", json=with_zones(bad)).status_code == 422
        out = client.post(f"/generate/{vendor}", json=with_zones(BASE)).text.lower()
        assert "password" not in out.replace("plaintext-password", "") and "mudarsenha" not in out


def test_mikrotik_follows_official_vlan_filtering_guide(client):
    s = client.post("/generate/mikrotik", json=BASE).text.splitlines()
    ports = [x for x in s if x.startswith("add bridge=bridge-lan interface=ether")]
    assert ports and all("ingress-filtering=yes" in x for x in ports)  # frame-types só vale com ingress-filtering
    bridge = next(x for x in s if x.startswith("/interface bridge add"))
    assert "ingress-filtering=yes" in bridge and "frame-types=admit-only-vlan-tagged" in bridge
    off = next(i for i, x in enumerate(s) if "vlan-filtering=no" in x)
    table = next(i for i, x in enumerate(s) if x.startswith("/interface bridge vlan"))
    on = max(i for i, x in enumerate(s) if "vlan-filtering=yes" in x)
    assert off < table < on  # cria sem filtrar, monta a tabela e só então ativa (evita lockout)


def test_mikrotik_keeps_chr_lab_fixes(client):
    """Achados do laboratório CHR 7.23.8 (30-31/10)."""
    s = client.post("/generate/mikrotik", json=BASE).text
    cmds = [x for x in s.splitlines() if not x.startswith("#")]
    assert not any(x.startswith("/user add") for x in cmds)  # B: sem senha, o import para pedindo password
    assert '/system clock set time-zone-autodetect=no time-zone-name="America/Fortaleza"' in cmds
    assert ":do { /ip service set reverse-proxy disabled=yes } on-error={}" in cmds  # C: 443 vinha ligado
    dhcp = [x for x in cmds if "/ip dhcp-client add" in x]  # A: o CHR já traz client na ether1
    assert dhcp and all(x.startswith(":if ([:len [/ip dhcp-client find interface=ether") for x in dhcp)


# Prefixos de comando do VyOS conferidos no código e na documentação oficiais. Comando fora desta lista = falha.
VYOS_VERIFIED = (
    "set system host-name ", "set system time-zone ", "set service ssh listen-address ",
    "set interfaces ethernet ", "set interfaces bridge ", "set nat source rule ",
    "set service dhcp-server shared-network-name ",
)


def vyos_lines(client, body=BASE):
    return client.post("/generate/vyos", json=body).text.splitlines()


def test_vyos_only_emits_verified_commands(client):
    cmds = [x for x in vyos_lines(client) if x and not x.startswith("#")]
    assert cmds[-2:] == ["commit", "save"]
    for x in cmds[:-2]:
        assert x.startswith(VYOS_VERIFIED), f"comando não conferido: {x}"
    assert not any("system login" in x for x in cmds)  # usuário não é gerado (exigiria segredo)


def test_vyos_translates_the_neutral_model(client):
    s = vyos_lines(client)
    for expected in [
        "set interfaces ethernet eth0 address 'dhcp'",  # porta 1 (WAN) = eth0
        "set interfaces bridge br0 enable-vlan",
        "set interfaces bridge br0 member interface eth1 native-vlan '10'",  # porta 2 acesso VLAN 10
        "set interfaces bridge br0 member interface eth4 allowed-vlan '30'",  # porta 5 tronco
        "set interfaces bridge br0 vif '10' address '192.168.10.1/24'",
        "set service dhcp-server shared-network-name 'VLAN10' subnet '192.168.10.0/24' subnet-id '10'",
        "set service dhcp-server shared-network-name 'VLAN10' subnet '192.168.10.0/24' range 0 start '192.168.10.100'",
        "set nat source rule 100 outbound-interface name 'eth0'",
        "set nat source rule 100 translation address 'masquerade'",
        "set service ssh listen-address '192.168.10.1'",  # gerência
        "set system time-zone 'America/Fortaleza'",
    ]:
        assert expected in s, expected
    dns = [x for x in s if "'VLAN10'" in x and "name-server" in x]
    assert len(dns) == 2  # 'name-server' aceita vários valores: um comando por servidor


# Palavras-chave de `set` do Fortinet conferidas no provider oficial (nomes da API = nomes da CLI).
FORTI_SET_OK = {
    "hostname", "vdom", "mode", "role", "alias", "type", "vlanid", "interface", "ip", "allowaccess",
    "status", "netmask", "default-gateway", "dns-service", "dns-server1", "dns-server2", "start-ip", "end-ip",
    "name", "srcintf", "dstintf", "srcaddr", "dstaddr", "action", "schedule", "service", "nat",
    "subnet", "intf", "srcaddr-negate",  # FortiOS CLI: firewall address e firewall local-in-policy.
}


def test_fortinet_only_emits_verified_fields(client):
    out = client.post("/generate/fortinet", json=BASE).text
    for x in (l.strip() for l in out.splitlines()):
        if x.startswith("set "):
            assert x.split()[1] in FORTI_SET_OK, f"campo não conferido: {x}"
    assert "timezone" not in out.replace("timezone,", "").replace("defina o timezone", "")  # tabela não verificada
    assert "config system admin" not in out and "set password" not in out


def test_fortinet_translates_the_neutral_model(client):
    s = client.post("/generate/fortinet", json=BASE).text
    for expected in [
        'set hostname "SW-CORE-01"',
        "set type vlan", "set vlanid 10", 'set interface "port5"',  # tronco = porta 5
        "set ip 192.168.10.1 255.255.255.0",
        "set start-ip 192.168.10.100", "set end-ip 192.168.10.200",
        "set nat enable", 'set name "vlan30-internet"',
    ]:
        assert expected in s, expected
    # allowaccess só na VLAN de gerência
    assert s.count("set allowaccess") == 1 and s.index("set allowaccess") < s.index('edit "vlan20"')


def test_fortinet_flags_vlan_without_trunk(client):
    body = copy.deepcopy(BASE)
    body["ports"][4]["trunk_vlans"] = [10, 20]  # VLAN 30 fica sem tronco
    s = client.post("/generate/fortinet", json=body).text
    assert 'edit "vlan30"' not in s and "AVISO: VLAN 30" in s


def test_paloalto_requires_zone_and_emits_sdk_paths(client):
    r = client.post("/generate/paloalto", json=BASE)
    assert r.status_code == 422 and "zone" in str(r.json())  # driver exige zona; nada é inventado
    s = client.post("/generate/paloalto", json=with_zones(BASE)).text
    dev = "/config/devices/entry[@name='localhost.localdomain']"
    for expected in [
        f"xpath={dev}/network/interface/ethernet/entry[@name='ethernet1/5']/layer3/units/entry[@name='ethernet1/5.10']",
        '<tag>10</tag><ip><entry name="192.168.10.1/24"/></ip>',
        "/zone/entry[@name='LAN']",
        "<network><layer3><member>ethernet1/5.10</member><member>ethernet1/5.20</member></layer3></network>",  # zona agrupa membros
        "/zone/entry[@name='GUEST']",
        "/network/virtual-router/entry[@name='default']",
        "validate full",
    ]:
        assert expected in s, expected
    assert "key=" not in s.lower() and "apikey" not in s.lower()  # chave de API nunca no payload
    cmds = [l for l in s.splitlines() if l and not l.startswith("#")]
    assert all(l.startswith(("xpath=", "element=")) for l in cmds)


def test_zone_is_validated(client):
    b = with_zones(BASE)
    b["vlans"][0]["zone"] = 'X"><evil/>'
    assert client.post("/validate", json=b).status_code == 422


def test_sophos_emits_set_blocks_without_credentials(client):
    assert client.post("/generate/sophos", json=BASE).status_code == 422  # exige zone
    s = client.post("/generate/sophos", json=with_zones(BASE)).text
    for expected in [
        '<Set operation="add">', "<Name>GERENCIA</Name>", "<Zone>LAN</Zone>", "<Zone>GUEST</Zone>",
        "<Interface>Port5</Interface>", "<Hardware>Port5.10</Hardware>", "<VLANID>10</VLANID>",
        "<IPv4Assignment>Static</IPv4Assignment>", "<IPAddress>192.168.10.1</IPAddress>", "<Netmask>255.255.255.0</Netmask>",
    ]:
        assert expected in s, expected
    body = "\n".join(l for l in s.splitlines() if not l.startswith("<!--"))
    assert "<Login>" not in body and "<Username>" not in body and "<Password>" not in body  # credencial só ao aplicar
    import xml.etree.ElementTree as ET
    ET.fromstring("<r>" + body + "</r>")  # XML bem formado


def test_vyos_output_has_no_question_mark(client):
    # Achado do teste em VM (2026-11-15): o shell interativo do VyOS consome "?" (abre a ajuda).
    assert not any("?" in x for x in vyos_lines(client))


def test_vyos_tells_how_to_check_the_dhcp_default_route(client):
    # Achado do teste em VM: a rota padrão do DHCP não ficou instalada após o primeiro commit.
    s = vyos_lines(client)
    assert "# run renew dhcp interface eth0" in s  # WAN = porta 1 = eth0
    assert s.index("save") < s.index("# run renew dhcp interface eth0")


def test_lab_results_are_a_list_of_text():
    for d in DRIVERS.values():
        lab = d.META.get("lab", [])
        assert isinstance(lab, list) and all(isinstance(x, str) and x for x in lab)


# ---------- isolamento entre VLANs (firewall de filtro) ----------
ISO = {**copy.deepcopy(BASE), "isolate_vlans": True}


def test_isolation_is_off_by_default_and_changes_nothing(client):
    for vendor in ("mikrotik", "vyos", "cisco"):
        out = client.post(f"/generate/{vendor}", json=BASE).text
        assert "firewall filter" not in out and "forward filter" not in out and "CONFIGRACK-ISO" not in out


def test_mikrotik_isolates_vlans_with_documented_matchers(client):
    out = client.post("/generate/mikrotik", json=ISO).text
    lines = out.splitlines()
    assert "/interface list add name=CONFIGRACK-VLANS" in out
    for v in BASE["vlans"]:
        assert f"/interface list member add list=CONFIGRACK-VLANS interface=vlan{v['id']}" in lines
    rules = [l for l in lines if l.startswith("/ip firewall filter add chain=forward")]
    # ordem importa: estabelecidas, inválidos, gerência, bloqueio
    assert "connection-state=established,related,untracked" in rules[0] and "action=accept" in rules[0]
    assert "connection-state=invalid" in rules[1] and "action=drop" in rules[1]
    mgmt = next(v["id"] for v in BASE["vlans"] if v["is_mgmt"])
    assert f"in-interface=vlan{mgmt}" in rules[2] and "out-interface-list=CONFIGRACK-VLANS" in rules[2] and "action=accept" in rules[2]
    assert "in-interface-list=CONFIGRACK-VLANS out-interface-list=CONFIGRACK-VLANS" in rules[3] and "action=drop" in rules[3]
    assert len(rules) == 4
    # a WAN não entra na lista: navegar na internet continua liberado
    wan = next(p["number"] for p in BASE["ports"] if p["role"] == "wan")
    assert f"interface=ether{wan}" not in "\n".join(l for l in lines if "list member" in l)


def test_vyos_isolates_vlans_with_documented_syntax(client):
    out = client.post("/generate/vyos", json=ISO).text
    for v in BASE["vlans"]:
        assert f"set firewall group interface-group CONFIGRACK-VLANS interface 'br0.{v['id']}'" in out
    fw = "set firewall ipv4 forward filter rule"
    mgmt = next(v["id"] for v in BASE["vlans"] if v["is_mgmt"])
    for line in (f"{fw} 10 action 'accept'", f"{fw} 10 state 'established'", f"{fw} 10 state 'related'",
                 f"{fw} 20 action 'drop'", f"{fw} 20 state 'invalid'",
                 f"{fw} 30 action 'accept'", f"{fw} 30 inbound-interface name 'br0.{mgmt}'",
                 f"{fw} 30 outbound-interface group 'CONFIGRACK-VLANS'",
                 f"{fw} 40 action 'drop'", f"{fw} 40 inbound-interface group 'CONFIGRACK-VLANS'",
                 f"{fw} 40 outbound-interface group 'CONFIGRACK-VLANS'"):
        assert line in out, line
    assert out.index("forward filter") < out.index("\ncommit")
    assert "?" not in out


def test_isolation_without_mgmt_vlan_still_blocks(client):
    body = copy.deepcopy(ISO)
    for v in body["vlans"]:
        v["is_mgmt"] = False
    out = client.post("/generate/mikrotik", json=body).text  # sanity só avisa; não é erro
    assert "in-interface-list=CONFIGRACK-VLANS out-interface-list=CONFIGRACK-VLANS" in out
    assert "gerencia alcanca" not in out


def test_drivers_declare_isolation_support():
    for vid in ("mikrotik", "vyos", "cisco", "fortinet"):
        assert DRIVERS[vid].META["isolates_vlans"]
    for vid in ("paloalto", "sophos"):
        assert not DRIVERS[vid].META.get("isolates_vlans")


# Comandos Cisco IOS XE lidos em página oficial (app/drivers/cisco.py META). Comando fora desta lista = falha.
CISCO_VERIFIED = (
    "hostname ", "clock timezone ", "no ip http server", "no ip http secure-server", "ip ssh version 2",
    "vlan ", " name ", "interface ", " description ", " switchport mode access", " switchport access vlan ",
    " switchport mode trunk", " switchport trunk allowed vlan ", " no shutdown", " shutdown",
    " ip address ", " ip nat inside", " ip nat outside", "ip dhcp excluded-address ", "ip dhcp pool ",
    " network ", " default-router ", " dns-server ", "ip access-list standard ", " permit ",
    "ip nat inside source list ", "access-list ", "line vty ", " access-class ", " transport input ssh", "end",
    "ip access-list extended ", " deny ip ", " ip access-group ",
)


@pytest.mark.parametrize("body", [BASE, ISO], ids=["sem-isolamento", "com-isolamento"])
def test_cisco_only_emits_verified_commands(client, body):
    out = client.post("/generate/cisco", json=body).text
    cmds = [x for x in out.splitlines() if x and not x.startswith("!")]
    for x in cmds:
        assert x.startswith(CISCO_VERIFIED), f"comando não conferido: {x}"
    assert not any(x.startswith("username") or "crypto key" in x for x in cmds)  # exigiriam senha ou valor inventado


def test_cisco_vty_uses_numbered_acl_and_timezone_offset(client):
    out = client.post("/generate/cisco", json=BASE).text
    assert "clock timezone BRT -3 0" in out  # IOS XE não aceita nome IANA
    assert "access-list 10 permit 192.168.10.0 0.0.0.255" in out
    assert " access-class 10 in" in out  # a doc diz que ACL nomeada não vale em linha
    assert "interface GigabitEthernet0/0/0\n description WAN Internet" in out  # WAN = porta roteada
    assert "interface GigabitEthernet0/1/3\n description Tronco" in out  # porta 5 = 4ª porta de switch
    assert " switchport trunk allowed vlan 10,20,30" in out  # sem espaços, como manda a doc
    assert "ip dhcp excluded-address 192.168.10.201 192.168.10.254" in out and " network 192.168.10.0 /24" in out
    assert " name WIFI_VISITANTES" in out
    assert "ip nat inside source list CONFIGRACK-NAT interface GigabitEthernet0/0/0 overload" in out


def test_cisco_truncates_vlan_name_to_vtp_limit(client):
    body = copy.deepcopy(BASE)
    body["vlans"][2]["name"] = "A" * 32
    out = client.post("/generate/cisco", json=body).text
    assert f" name {'A' * 20}\n" in out


def test_cisco_isolates_vlans_with_acl_on_each_non_mgmt_svi(client):
    out = client.post("/generate/cisco", json=ISO).text
    # BASE: gerência 10 (192.168.10.0/24), 20 e 30 comuns
    assert "CONFIGRACK-ISO-V10" not in out  # a gerência alcança todas
    for vid, other in ((20, 30), (30, 20)):
        block = (f"ip access-list extended CONFIGRACK-ISO-V{vid}\n"
                 f" permit tcp 192.168.{vid}.0 0.0.0.255 192.168.10.0 0.0.0.255 established\n"
                 f" deny ip 192.168.{vid}.0 0.0.0.255 192.168.10.0 0.0.0.255\n"
                 f" deny ip 192.168.{vid}.0 0.0.0.255 192.168.{other}.0 0.0.0.255\n"
                 f" permit ip any any\n"
                 f"interface Vlan{vid}\n ip access-group CONFIGRACK-ISO-V{vid} in")
        assert block in out, vid
    assert out.index("CONFIGRACK-ISO") < out.index("\nend\n")


def test_cisco_isolation_without_mgmt_blocks_all_and_has_no_established(client):
    body = copy.deepcopy(ISO)
    for v in body["vlans"]:
        v["is_mgmt"] = False
    out = client.post("/generate/cisco", json=body).text
    assert out.count("ip access-list extended CONFIGRACK-ISO-V") == len(body["vlans"])
    assert "established" not in out


def test_huawei_v200_access_and_vlanif(client):
    result = client.post("/generate/huawei", json=BASE)
    assert result.status_code == 200
    assert "interface Vlanif20\n ip address 192.168.20.1 255.255.255.0" in result.text
    assert "interface GigabitEthernet0/0/2\n port link-type access\n port default vlan 10" in result.text


# Recuperado da branch backup/pc-local-2811 (28/11): isolamento e gerência por origem no FortiOS.
def test_fortinet_isolamento_e_gerencia_por_origem(client):
    forti = client.post("/generate/fortinet", json=ISO).text
    assert "set srcaddr-negate enable" in forti and 'set service "HTTPS" "SSH"' in forti
    assert "set action deny" in forti.split("edit 50020", 1)[1].split("next", 1)[0]
    assert "set action accept" in forti.split("edit 50010", 1)[1].split("next", 1)[0]  # gerência alcança todas
    base = client.post("/generate/fortinet", json=BASE).text
    assert "NC-ISO-" not in base  # sem isolate_vlans, nenhuma política de isolamento
