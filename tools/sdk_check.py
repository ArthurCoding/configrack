"""Confere a saída dos drivers de API (Palo Alto e Sophos) contra os SDKs oficiais dos fabricantes, sem equipamento.

Roda no job "sdks" de .github/workflows/testes.yml. As VMs desses firewalls exigem conta e licença do fabricante;
os SDKs são públicos e são o que o próprio fabricante usa para montar as chamadas de API.

Palo Alto (pan-os-python, PaloAltoNetworks): para cada bloco gerado, monta o mesmo objeto no SDK
(Layer3Subinterface, Zone, VirtualRouter, import no vsys) e exige o MESMO xpath e o MESMO XML do elemento.
Sophos (sophosfirewall-python, publicado pela Sophos): o SDK só lê VLANs; dele vêm o envelope da requisição
(<Request><Login/><Set operation="add">) e a tag/chave do objeto (VLAN / Name). Os campos internos da VLAN seguem
conferidos só na documentação oficial do driver: isso aparece no resumo.

Isto NÃO substitui um firewall: prova que o formato é o do fabricante, não que o equipamento aceita a configuração.
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.drivers import DRIVERS  # noqa: E402
from app.models import Config  # noqa: E402

TOPOLOGIES = [ROOT / "lab/mikrotik-chr/topologia-lab.json", ROOT / "lab/vyos/topologia-lab.json"]
SUMMARY = os.environ.get("GITHUB_STEP_SUMMARY")
falhas: list[str] = []


def report(line: str = "") -> None:
    print(line)
    if SUMMARY:
        with open(SUMMARY, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def checar(cond: bool, msg: str) -> None:
    report(f"- {'OK' if cond else 'FALHOU'} {msg}")
    if not cond:
        falhas.append(msg)


def canon(xml: str) -> str:
    """XML canônico (sem espaços entre tags, atributos em ordem) para comparar conteúdo, não formatação."""
    return ET.tostring(ET.fromstring(xml), encoding="unicode", short_empty_elements=True)


def cenarios():
    """As topologias de laboratório, com uma zona só e com uma zona por VLAN (o PAN-OS exige zona)."""
    for topo in TOPOLOGIES:
        base = json.loads(topo.read_text(encoding="utf-8"))
        for modo in ("uma zona", "zona por VLAN"):
            cfg = json.loads(json.dumps(base))
            for v in cfg["vlans"]:
                v["zone"] = "LAN" if modo == "uma zona" else f"Z-{v['name']}"
            yield f"{topo.parent.name} ({modo})", Config(**cfg)


def blocos_paloalto(texto: str) -> list[tuple[str, str]]:
    linhas = texto.splitlines()
    return [(linhas[i][len("xpath="):], linhas[i + 1][len("element="):])
            for i in range(len(linhas) - 1) if linhas[i].startswith("xpath=") and linhas[i + 1].startswith("element=")]


def paloalto() -> None:
    from panos.firewall import Firewall
    from panos.network import EthernetInterface, Layer3Subinterface, VirtualRouter, Zone

    report("## Palo Alto · saída do driver x SDK oficial pan-os-python")
    for nome, cfg in cenarios():
        report(f"### {nome}")
        gerado = blocos_paloalto(DRIVERS["paloalto"].generate(cfg))
        fw = Firewall()
        fw.vsys = "vsys1"
        esperado, subs, zonas = [], [], {}
        trunks = [p for p in cfg.ports if p.role == "trunk"]
        for v in cfg.vlans:
            parent = next((p for p in trunks if v.id in p.trunk_vlans), None)
            if not parent:
                continue
            eth = EthernetInterface(f"ethernet1/{parent.number}", mode="layer3")
            fw.add(eth)
            prefix = str(v.subnet).split("/")[1]
            sub = Layer3Subinterface(f"ethernet1/{parent.number}.{v.id}", tag=v.id, ip=(f"{v.gateway}/{prefix}",))
            eth.add(sub)
            subs.append(sub)
            zonas.setdefault(v.zone, []).append(sub.name)
            esperado.append((f"subinterface {sub.name}", sub))
        for z, membros in zonas.items():
            zona = Zone(z, mode="layer3", interface=membros)
            fw.add(zona)
            esperado.append((f"zona {z}", zona))
        vr = VirtualRouter("default", interface=[s.name for s in subs])
        fw.add(vr)
        esperado.append(("virtual router default", vr))

        checar(len(gerado) == len(esperado) + 1, f"{len(gerado)} chamadas set geradas (esperado {len(esperado) + 1}, com o import no vsys)")
        for (rotulo, obj), (xpath, elemento) in zip(esperado, gerado):
            sdk = ET.fromstring(obj.element_str())
            filhos_sdk = "".join(ET.tostring(c, encoding="unicode") for c in sdk)
            checar(xpath == obj.xpath(), f"{rotulo}: xpath igual ao do SDK")
            checar(canon(f"<x>{elemento}</x>") == canon(f"<x>{filhos_sdk}</x>"), f"{rotulo}: elemento XML igual ao do SDK")
        if subs and len(gerado) == len(esperado) + 1:
            xpath, elemento = gerado[-1]
            checar(xpath == subs[0].xpath_import_base(), "import no vsys1: xpath igual ao do SDK (xpath_import_base)")
            membros = [m.text for m in ET.fromstring(f"<x>{elemento}</x>")]
            checar(membros == [s.name for s in subs], f"import no vsys1: membros {membros}")
        report()


def sophos() -> None:
    import inspect

    from sophosfirewall_python import api_client, network

    report("## Sophos · saída do driver x SDK oficial sophosfirewall-python")
    fonte_get = inspect.getsource(network.Vlan)
    fonte_cliente = inspect.getsource(api_client)
    checar('xml_tag="VLAN"' in fonte_get and 'key="Name"' in fonte_get, "o SDK identifica VLAN pela tag <VLAN> e pela chave <Name>")
    checar('<Set operation="{{ set_operation }}">' in fonte_cliente.replace("{{{{", "{{").replace("}}}}", "}}")
           and 'set_operation: str = "add"' in fonte_cliente, "o SDK envia criação como <Set operation=\"add\"> dentro de <Request>")
    for nome, cfg in cenarios():
        texto = DRIVERS["sophos"].generate(cfg)
        sem_comentarios = re.sub(r"<!--.*?-->", "", texto, flags=re.S)
        try:
            raiz = ET.fromstring(f"<Request><Login><Username>u</Username><Password>p</Password></Login>{sem_comentarios}</Request>")
        except ET.ParseError as e:
            checar(False, f"{nome}: XML bem formado ({e})")
            continue
        sets = raiz.findall("Set")
        ok = bool(sets) and all(s.get("operation") == "add" and len(s) == 1 and s[0].tag == "VLAN" for s in sets)
        checar(ok, f"{nome}: {len(sets)} bloco(s) <Set operation=\"add\"><VLAN> dentro do envelope do SDK")
        vlans = [s[0] for s in sets]
        checar(all((v.findtext("Name") or "").strip() for v in vlans), f"{nome}: toda VLAN tem <Name> (chave do SDK)")
        ids = sorted(int(v.findtext("VLANID")) for v in vlans)
        checar(ids == sorted(v.id for v in cfg.vlans), f"{nome}: VLANID {ids} batem com a topologia")
    report("- Campos internos da VLAN (Zone, Interface, Hardware, IPv4...): conferidos só na documentação oficial; o SDK não os cria.")
    report()


def main() -> int:
    paloalto()
    sophos()
    if falhas:
        report("**Falhou:** " + "; ".join(falhas))
        return 1
    report("**Palo Alto e Sophos conferidos contra os SDKs oficiais** (formato de API; não substitui o firewall).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
