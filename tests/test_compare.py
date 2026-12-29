import copy
from pathlib import Path

from app.compare import compare_mikrotik
from app.drivers import mikrotik
from app.importer import parse_mikrotik
from app.models import Config

EXEMPLO = (Path(__file__).parent / "fixtures" / "mikrotik-export-exemplo.rsc").read_text(encoding="utf-8")
LIMPO = "# 2026-12-29 by RouterOS 7.16\n/ip dhcp-client\nadd interface=ether1\n"
PLANO = {
    "hostname": "SW-CORE-01", "timezone": "America/Fortaleza", "admin_user": "admin", "isolate_vlans": True,
    "vlans": [{"id": 10, "name": "GERENCIA", "subnet": "192.168.10.0/24", "gateway": "192.168.10.1", "is_mgmt": True},
              {"id": 20, "name": "SERVIDORES", "subnet": "192.168.20.0/24", "gateway": "192.168.20.1"}],
    "ports": [{"number": 1, "role": "wan"}, {"number": 2, "role": "access", "access_vlan": 10},
              {"number": 3, "role": "access", "access_vlan": 20}, {"number": 4, "role": "trunk", "trunk_vlans": [10, 20]}],
}


def roda(texto, **muda):
    r = compare_mikrotik(Config(**{**copy.deepcopy(PLANO), **muda}), texto)
    return r["counts"], {s: [f"{i['title']} | {i['detail']}" for i in r["items"] if i["status"] == s] for s in r["counts"]}


def test_equipamento_limpo_nao_tem_conflito():
    c, i = roda(LIMPO)
    assert c["conflito"] == c["atencao"] == c["fica"] == 0 and c["cria"] > 15
    assert any("Cliente DHCP" in x for x in i["igual"])  # o script nao repete o que ja existe na WAN
    assert any("winbox" in x and "qualquer origem → 192.168.10.0/24" in x for x in i["altera"])


def test_reaplicar_o_mesmo_script_e_tudo_conflito():
    """O script gerado, lido como se fosse o export, descreve o equipamento ja configurado."""
    c, i = roda("# by RouterOS 7.16\n" + mikrotik.generate(Config(**PLANO)))
    assert c["cria"] <= 1 and c["fica"] == 0, i  # o dhcp-client do script fica dentro de um :if
    assert c["altera"] <= 1 and c["conflito"] > 15


def test_export_existente_mostra_conflitos_e_o_que_fica():
    c, i = roda(EXEMPLO)
    conf = " ".join(i["conflito"])
    assert "ether2 em bridge-lan, pvid 10 | Já existe: ether2 em bridge, pvid 10" in conf and "vlan10" in conf
    assert any("Loja Exemplo Core → SW-CORE-01" in x for x in i["altera"])
    fica = " ".join(i["fica"])
    assert "vlan30" in fica and "ether5 em bridge" in fica and "Bridge: bridge" in fica


def test_porta_renomeada_vlan_com_outro_nome_e_subrede_em_uso():
    texto = ("/interface ethernet\nset [ find default-name=ether2 ] name=ether2-sala\n"
             "/interface vlan\nadd interface=ether5 name=vlan-gerencia vlan-id=10\n"
             "/ip address\nadd address=192.168.20.254/24 interface=ether6\n"
             "/interface bridge port\nadd bridge=b interface=ether1\n"
             "/ip firewall filter\nadd action=accept chain=forward\n")
    _, i = roda(texto)
    assert any("ether2" in x and "ether2-sala" in x for x in i["conflito"])
    at = " ".join(i["atencao"])
    for trecho in ("VLAN 10 já existe com outro nome", "Sub-rede 192.168.20.0/24 já está em uso", "ether1 é a WAN", "Regras de forward que já existem: 1"):
        assert trecho in at, trecho


def test_nome_de_interface_repetido_em_outro_menu_e_conflito():
    _, i = roda("/interface wireguard\nadd name=vlan10\n")
    assert any("vlan10" in x for x in i["conflito"])


def test_export_com_valores_estranhos_nao_quebra():
    c, _ = roda("/ip address\nadd address=xx interface=a\nadd address=fd00::1/64 interface=b\nadd interface=c\n"
                "/interface bridge vlan\nadd bridge=bridge-lan vlan-ids=5-15,x,9999-1\n/interface vlan\nadd vlan-id=10\n/ip service\nset\n")
    assert c["conflito"] == 1  # vlan-ids=5-15 cobre a VLAN 10


def test_topologia_importada_do_export_compara_com_ele_mesmo():
    cfg = parse_mikrotik(EXEMPLO)["config"]
    cfg["vlans"][0]["is_mgmt"] = True
    r = compare_mikrotik(Config(**cfg), EXEMPLO)
    assert r["counts"]["conflito"] > 5


def test_endpoint(anon, client):
    r = client.post("/compare/mikrotik", json={"cfg": PLANO, "text": LIMPO})
    assert r.status_code == 200 and r.json()["counts"]["conflito"] == 0
    assert client.post("/compare/mikrotik", json={"cfg": PLANO, "text": "ola mundo"}).status_code == 422
    ruim = {**PLANO, "ports": PLANO["ports"][1:]}
    assert client.post("/compare/mikrotik", json={"cfg": ruim, "text": LIMPO}).status_code == 422
    client.post("/auth/logout")
    assert client.post("/compare/mikrotik", json={"cfg": PLANO, "text": LIMPO}).status_code == 401
