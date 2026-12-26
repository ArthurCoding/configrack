import pytest
from app.importer import parse_mikrotik
from app.models import Config, sanity

EXPORT = r"""# 2026-11-28 by RouterOS 7.16
/interface bridge
add name=bridge vlan-filtering=yes
/interface vlan
add interface=bridge name=vlan10 vlan-id=10 comment=gerencia
add interface=bridge name=vlan20 vlan-id=20
/interface bridge port
add bridge=bridge interface=ether2 pvid=10
add bridge=bridge interface=ether3 pvid=20
add bridge=bridge interface=ether5
add bridge=bridge interface=wlan1
/interface bridge vlan
add bridge=bridge tagged=bridge,ether5 \
    vlan-ids=10,20
/interface list member
add interface=ether1 list=WAN
/ip address
add address=192.168.10.1/24 interface=vlan10
add address=192.168.20.1/24 interface=vlan20
/ip dhcp-server
add interface=vlan20 name=dhcp20
/ip dns
set allow-remote-requests=yes
/ip service
set telnet disabled=yes
set ftp disabled=yes
/system identity
set name="SW Core 01"
"""


def test_mikrotik_export_vira_topologia_valida():
    out = parse_mikrotik(EXPORT)
    c = out["config"]
    assert c["hostname"] == "SW-Core-01"
    assert [(v["id"], v["name"], v["dhcp"]) for v in c["vlans"]] == [(10, "GERENCIA", False), (20, "VLAN20", True)]
    roles = {p["number"]: (p["role"], p["access_vlan"], p["trunk_vlans"]) for p in c["ports"]}
    assert roles == {1: ("wan", None, []), 2: ("access", 10, []), 3: ("access", 20, []), 5: ("trunk", None, [10, 20])}
    c["vlans"][0]["is_mgmt"] = True  # o usuário marca no editor
    assert not [i for i in sanity(Config(**c)) if i["level"] == "error"]

    msgs = " ".join(r["message"] for r in out["recommendations"])
    assert "telnet" not in msgs and "ftp" not in msgs  # desligados no export
    assert "www" in msgs and "api" in msgs and "drop na chain input" in msgs and "allow-remote-requests" in msgs


def test_texto_vazio_ou_lixo_nao_quebra():
    out = parse_mikrotik("nada a ver\n/ip address\nadd address=999.1.1.1/24 interface=x\n\"aspas")
    assert out["config"]["vlans"] == [] and out["ignored"]


@pytest.mark.parametrize("texto", [
    "", "ola mundo", "\x00\x01" * 50,
    "hostname SW1\ninterface Vlan10\n ip address 10.0.0.1 255.255.255.0\n",  # Cisco
    "set system host-name 'r1'\nset interfaces ethernet eth0 address dhcp\n",  # VyOS
    "/etc/hosts\nset algo=1\n",  # caminho que não é menu do RouterOS
])
def test_arquivo_que_nao_e_export_e_recusado_sem_alerta_falso(client, texto):
    r = client.post("/import/mikrotik", json={"text": texto})
    assert r.status_code == 422 and "/export do RouterOS" in r.json()["detail"]


@pytest.mark.parametrize("texto", [
    "# 2026-12-26 10:00:00 by RouterOS 7.16\n# software id = \n",  # roteador quase no padrão de fábrica
    "/ip address add address=10.0.0.1/24 interface=ether2\n",  # seção e comando na mesma linha
])
def test_export_curto_continua_aceito(client, texto):
    assert client.post("/import/mikrotik", json={"text": texto}).status_code == 200


def test_endpoint_exige_login_e_devolve_rascunho(anon, client):
    r = client.post("/import/mikrotik", json={"text": EXPORT})
    assert r.status_code == 200 and r.json()["config"]["hostname"] == "SW-Core-01"
    client.post("/auth/logout")
    assert client.post("/import/mikrotik", json={"text": EXPORT}).status_code == 401


def test_valores_invalidos_vao_para_ignorados_sem_erro_500():
    texto = ("/interface vlan\nadd interface=bridge name=v9 vlan-id=9999\nadd interface=bridge name=v0 vlan-id=0\n"
             "add interface=bridge name=vx vlan-id=abc\nadd interface=bridge name=v30 vlan-id=30\n"
             "/ip address\nadd address=10.0.30.1/24 interface=v30\n"
             "/interface bridge port\nadd bridge=bridge interface=ether2 pvid=abc\nadd bridge=bridge interface=ether3 pvid=5000\n"
             "/interface bridge vlan\nadd bridge=bridge tagged=ether4 vlan-ids=30,4095,x\n")
    out = parse_mikrotik(texto)
    assert [v["id"] for v in out["config"]["vlans"]] == [30]
    ign = " ".join(out["ignored"])
    for trecho in ("vlan-id inválido (use 1 a 4094): 9999", ": 0", ": abc", "ether2: pvid inválido", "ether3: pvid inválido (use 1 a 4094): 5000"):
        assert trecho in ign, trecho
    portas = {p["number"]: p for p in out["config"]["ports"]}
    assert portas[4]["trunk_vlans"] == [30]  # 4095 e "x" descartados
    assert portas[2]["role"] == "disabled" and portas[3]["role"] == "disabled"


def test_endpoint_com_pvid_invalido_responde_200_com_aviso(client):
    r = client.post("/import/mikrotik", json={"text": "/interface bridge port\nadd bridge=b interface=ether2 pvid=abc\n"})
    assert r.status_code == 200 and "pvid inválido" in " ".join(r.json()["ignored"])


@pytest.mark.parametrize("regra, protege", [
    ("add action=drop chain=input", True),
    ("add action=drop chain=input in-interface-list=!LAN", True),  # regra padrão de fábrica
    ("add action=drop chain=input in-interface-list=WAN log=yes", True),
    ("add action=drop chain=input in-interface=ether1", True),  # ether1 é a WAN deste export
    ("add action=drop chain=input disabled=yes", False),
    ("add action=drop chain=input connection-state=invalid", False),
    ("add action=drop chain=input src-address-list=ruins", False),
    ("add action=drop chain=input dst-port=23 protocol=tcp", False),
    ("add action=drop chain=input in-interface-list=LAN", False),
    ("add action=drop chain=input in-interface=ether5", False),
])
def test_drop_na_input_so_conta_quando_fecha_a_wan(regra, protege):
    """Regra desligada ou que só pega parte do tráfego não pode calar o aviso: seria dizer que está protegido sem estar."""
    out = parse_mikrotik(f"/ip dhcp-client\nadd interface=ether1\n/ip firewall filter\n{regra}\n")
    avisou = any("drop na chain input" in r["message"] for r in out["recommendations"])
    assert avisou is not protege
