"""Verificação offline da configuração Fortinet (FortiOS) gerada, com o Batfish (sem equipamento nem VM).

Roda no job "batfish" de .github/workflows/testes.yml, depois de tools/batfish_check.py (Cisco).
O FortiGate-VM exige conta FortiCare e licença; por isso a conferência aqui é a do modelo do Batfish:
1. O Batfish leu o arquivo (fileParseStatus diferente de FAILED). Linhas que ele não modela são listadas no resumo.
2. Com isolate_vlans: tráfego novo da VLAN comum para a de gerência é negado (traceroute termina em DENIED_*) e da
   gerência para a VLAN comum é aceito (chega na sub-rede).
3. Mutação: invertendo a política NC-ISO de bloqueio o tráfego passa, e sem a política NC-ISO da gerência ela é
   negada. Isso prova que as decisões vêm das políticas geradas, não só da negação implícita do FortiOS.
As linhas de comentário (#) saem antes da leitura: são orientações para quem aplica, não configuração.
As portas físicas (portN) e os objetos de fábrica "all"/"ALL", que já existem no equipamento, são declarados antes.

Isto NÃO substitui um FortiGate: o Batfish modela interfaces, endereços e políticas, não o hardware nem o FortiOS real.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pybatfish.client.session import Session  # noqa: E402
from pybatfish.datamodel import HeaderConstraints  # noqa: E402
from pybatfish.datamodel.flow import MatchTcpFlags, TcpFlags  # noqa: E402

from app.drivers import DRIVERS  # noqa: E402
from app.models import Config  # noqa: E402

TOPOLOGIES = [ROOT / "lab/mikrotik-chr/topologia-lab.json", ROOT / "lab/vyos/topologia-lab.json"]
SUMMARY = os.environ.get("GITHUB_STEP_SUMMARY")
DENIED = ("DENIED_IN", "DENIED_OUT")
CHEGA = ("DELIVERED_TO_SUBNET", "ACCEPTED", "EXITS_NETWORK", "NEIGHBOR_UNREACHABLE")


def report(line: str = "") -> None:
    print(line)
    if SUMMARY:
        with open(SUMMARY, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def host_in(subnet: str) -> str:
    return subnet.split("/")[0].rsplit(".", 1)[0] + ".50"


def preparar(cfg: Config, texto: str) -> str:
    limpo = "\n".join(l for l in texto.splitlines() if not l.lstrip().startswith("#")) + "\n"
    # Num FortiGate as portas físicas e os objetos "all"/"ALL" já existem; o script só os usa. O Batfish precisa vê-los.
    portas = "".join(f'    edit "port{p.number}"\n        set vdom "root"\n        set type physical\n    next\n' for p in cfg.ports)
    fabrica = ('config firewall address\n    edit "all"\n    next\nend\n'
               'config firewall service custom\n    edit "ALL"\n        set protocol IP\n    next\nend\n')
    return f"config system interface\n{portas}end\n" + fabrica + limpo


def bloco(texto: str, politica: int) -> tuple[int, int]:
    """Início e fim (depois do 'next') do bloco 'edit <politica>' em config firewall policy."""
    ini = texto.index(f"    edit {politica}\n")
    fim = texto.index("    next\n", ini) + len("    next\n")
    return ini, fim


def check(bf: Session, topo: Path) -> list[str]:
    cfg = Config(**{**json.loads(topo.read_text(encoding="utf-8")), "isolate_vlans": True})
    mgmt = next(v for v in cfg.vlans if v.is_mgmt)
    other = next(v for v in cfg.vlans if not v.is_mgmt)
    node = cfg.hostname.lower()
    gerado = preparar(cfg, DRIVERS["fortinet"].generate(cfg))
    falhas: list[str] = []

    def carregar(texto: str, nome: str) -> None:
        with tempfile.TemporaryDirectory() as snap:
            (Path(snap) / "configs").mkdir()
            (Path(snap) / "configs" / f"{cfg.hostname}.conf").write_text(texto, encoding="utf-8")
            bf.init_snapshot(snap, name=nome, overwrite=True)

    def trace(origem_vlan, src, dst):
        tr = bf.q.traceroute(
            startLocation=f'@enter("{node}"["vlan{origem_vlan}"])',
            headers=HeaderConstraints(srcIps=src, dstIps=dst, applications=["ssh"], tcpFlags=[MatchTcpFlags(TcpFlags(syn=True))]),
        ).answer().frame()
        return sorted({t.disposition for _, r in tr.iterrows() for t in r["Traces"]}) if len(tr) else []

    def esperar(label, disp, esperado):
        ok = bool(disp) and all(d in esperado for d in disp)
        report(f"- {label}: `{', '.join(disp) or 'sem trace'}` (esperado {' ou '.join(esperado[:2])}) {'OK' if ok else 'FALHOU'}")
        if not ok:
            falhas.append(f"{topo.name}: {label} deu {disp}")

    src_o, src_m = host_in(str(other.subnet)), host_in(str(mgmt.subnet))
    report(f"### Fortinet · {topo.relative_to(ROOT)} (hostname {cfg.hostname}, isolate_vlans=True)")
    carregar(gerado, f"fortinet-{topo.parent.name}")
    for _, row in bf.q.fileParseStatus().answer().frame().iterrows():
        report(f"- fileParseStatus: `{row['Status']}` · formato detectado: `{row.get('File_Format', '?')}`")
        if row["Status"] == "FAILED":
            falhas.append(f"{topo.name}: fileParseStatus = FAILED")
    avisos = bf.q.parseWarning().answer().frame()
    report(f"- {len(avisos)} linha(s) que o Batfish não modela (DHCP, papel e acesso da interface, local-in): informativo")
    for _, row in bf.q.undefinedReferences().answer().frame().iterrows():
        report(f"- referência indefinida: `{row['Ref_Name']}` ({row['Struct_Type']})")
        falhas.append(f"{topo.name}: referência indefinida {row['Ref_Name']}")
    esperar(f"VLAN {other.id} -> VLAN {mgmt.id} (conexão nova)", trace(other.id, src_o, src_m), DENIED)
    esperar(f"VLAN {mgmt.id} -> VLAN {other.id} (gerência alcança)", trace(mgmt.id, src_m, src_o), CHEGA)

    # Mutação 1: a política NC-ISO de bloqueio vira liberação -> o tráfego passa. Prova que é ela que casa com esse fluxo.
    ini, fim = bloco(gerado, 50000 + other.id)
    m1 = gerado[:ini] + gerado[ini:fim].replace("set action deny", "set action accept") + gerado[fim:]
    carregar(m1, f"fortinet-{topo.parent.name}-m1")
    esperar(f"mutação: NC-ISO-{other.id} trocada para accept, VLAN {other.id} -> VLAN {mgmt.id}", trace(other.id, src_o, src_m), CHEGA)

    # Mutação 2: sem a política NC-ISO da gerência -> a gerência é negada. Prova que a liberação vem dela.
    ini, fim = bloco(gerado, 50000 + mgmt.id)
    carregar(gerado[:ini] + gerado[fim:], f"fortinet-{topo.parent.name}-m2")
    esperar(f"mutação: sem NC-ISO-{mgmt.id}, VLAN {mgmt.id} -> VLAN {other.id}", trace(mgmt.id, src_m, src_o), DENIED)
    report()
    return falhas


def main() -> int:
    bf = Session(host=os.environ.get("BATFISH_HOST", "localhost"))
    bf.set_network("configrack-fortinet")
    report("## Batfish · configuração Fortinet (FortiOS) gerada")
    falhas = [f for topo in TOPOLOGIES for f in check(bf, topo)]
    if falhas:
        report("**Falhou:** " + "; ".join(falhas))
        return 1
    report("**Fortinet aprovado no Batfish** (modelo de configuração; não substitui FortiGate real).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
