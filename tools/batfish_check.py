"""Verificação offline da configuração Cisco IOS XE gerada, com o Batfish (sem equipamento).

Roda no GitHub Actions (job "batfish" em .github/workflows/testes.yml), com o container batfish/allinone.
Localmente: docker run -d -p 9996:9996 -p 9997:9997 batfish/allinone  e depois  python tools/batfish_check.py

O que confere, para cada topologia de laboratório:
1. O Batfish leu o arquivo inteiro (fileParseStatus = PASSED) e sem linhas não reconhecidas (parseWarning).
2. A ACL das linhas vty (acesso administrativo) permite SSH vindo da VLAN de gerência e recusa de outra VLAN.
3. Com isolate_vlans (a topologia é conferida das duas formas):
   - SYN da VLAN comum para a gerência: DENY na ACL CONFIGRACK-ISO-V<n>; resposta (ACK) de sessão aberta pela gerência: PERMIT;
   - VLAN comum para a internet: PERMIT; traceroute da VLAN comum até a gerência: DENIED_IN.
   Sem isolate_vlans, o traceroute só informa (o esperado é chegar).

Isto NÃO substitui o laboratório: o Batfish modela o plano de controle e os filtros, não o hardware.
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


def report(line: str = "") -> None:
    print(line)
    if SUMMARY:
        with open(SUMMARY, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def host_in(subnet: str) -> str:
    """Um endereço de host qualquer (o .50) dentro da sub-rede, para os testes."""
    base = subnet.split("/")[0].rsplit(".", 1)[0]
    return f"{base}.50"


def check(bf: Session, topo: Path, isolate: bool) -> list[str]:
    cfg = Config(**{**json.loads(topo.read_text(encoding="utf-8")), "isolate_vlans": isolate})
    text = DRIVERS["cisco"].generate(cfg)
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as snap:
        (Path(snap) / "configs").mkdir()
        (Path(snap) / "configs" / f"{cfg.hostname}.cfg").write_text(text, encoding="utf-8")
        bf.init_snapshot(snap, name=f"{topo.parent.name}-{'iso' if isolate else 'base'}", overwrite=True)

    report(f"### {topo.relative_to(ROOT)} (hostname {cfg.hostname}, isolate_vlans={isolate})")
    status = bf.q.fileParseStatus().answer().frame()
    for _, row in status.iterrows():
        report(f"- fileParseStatus: `{row['Status']}`")
        if row["Status"] != "PASSED":
            failures.append(f"{topo.name}: fileParseStatus = {row['Status']}")
    warnings = bf.q.parseWarning().answer().frame()
    if len(warnings):
        report("- Linhas não reconhecidas ou com aviso:")
        for _, row in warnings.iterrows():
            report(f"  - linha {row['Line']}: `{row['Text']}` ({row['Comment']})")
        failures.append(f"{topo.name}: {len(warnings)} aviso(s) de leitura")
    else:
        report("- parseWarning: nenhum")

    mgmt = next((v for v in cfg.vlans if v.is_mgmt), None)
    other = next((v for v in cfg.vlans if not v.is_mgmt), None)
    if mgmt and other:
        node = cfg.hostname.lower()
        for src, expected in ((host_in(str(mgmt.subnet)), "PERMIT"), (host_in(str(other.subnet)), "DENY")):
            ans = bf.q.testFilters(
                headers=HeaderConstraints(srcIps=src, dstIps=str(mgmt.gateway), applications=["ssh"]),
                nodes=f'"{node}"', filters='"10"',  # nome numérico precisa de aspas na gramática de especificadores
            ).answer().frame()
            got = ans.iloc[0]["Action"] if len(ans) else "SEM RESPOSTA"
            ok = got == expected
            report(f"- SSH de {src} na ACL de vty: `{got}` (esperado {expected}) {'OK' if ok else 'FALHOU'}")
            if not ok:
                failures.append(f"{topo.name}: SSH de {src} deu {got}, esperado {expected}")

        def expect(label, got, expected):
            ok = got == expected
            report(f"- {label}: `{got}` (esperado {expected}) {'OK' if ok else 'FALHOU'}")
            if not ok:
                failures.append(f"{topo.name} isolate={isolate}: {label} deu {got}, esperado {expected}")

        if isolate:
            acl = f'"CONFIGRACK-ISO-V{other.id}"'
            src, dst = host_in(str(other.subnet)), host_in(str(mgmt.subnet))
            for label, hc, expected in (
                (f"SYN {src} -> {dst}:22", HeaderConstraints(srcIps=src, dstIps=dst, applications=["ssh"],
                    tcpFlags=[MatchTcpFlags(TcpFlags(syn=True), useAck=True)]), "DENY"),
                (f"resposta ACK {src}:22 -> {dst}", HeaderConstraints(srcIps=src, dstIps=dst, ipProtocols=["tcp"], srcPorts="22",
                    tcpFlags=[MatchTcpFlags(TcpFlags(ack=True), useSyn=False, useFin=False, usePsh=False, useUrg=False,
                                            useCwr=False, useEce=False, useRst=False)]), "PERMIT"),
                (f"{src} -> internet (8.8.8.8:443)", HeaderConstraints(srcIps=src, dstIps="8.8.8.8", applications=["https"]), "PERMIT"),
            ):
                ans = bf.q.testFilters(headers=hc, nodes=f'"{node}"', filters=acl).answer().frame()
                expect(label + f" na ACL {acl}", ans.iloc[0]["Action"] if len(ans) else "SEM RESPOSTA", expected)

        tr = bf.q.traceroute(
            startLocation=f'@enter("{node}"["Vlan{other.id}"])',
            headers=HeaderConstraints(srcIps=host_in(str(other.subnet)), dstIps=host_in(str(mgmt.subnet)), applications=["ssh"],
                                      tcpFlags=[MatchTcpFlags(TcpFlags(syn=True))]),  # conexão nova
        ).answer().frame()
        dispositions = sorted({t.disposition for _, r in tr.iterrows() for t in r["Traces"]}) if len(tr) else []
        got = ", ".join(dispositions) or "sem trace"
        if isolate:
            expect(f"traceroute VLAN {other.id} -> VLAN {mgmt.id}", got, "DENIED_IN")
        else:
            report(f"- Informativo: traceroute VLAN {other.id} -> VLAN {mgmt.id}: {got} (sem isolamento, o esperado é chegar)")
    report()
    return failures


def main() -> int:
    bf = Session(host=os.environ.get("BATFISH_HOST", "localhost"))
    bf.set_network("netconfig-pro")
    report("## Batfish: configuração Cisco IOS XE gerada")
    failures = [f for topo in TOPOLOGIES for isolate in (False, True) for f in check(bf, topo, isolate)]
    if failures:
        report("**Falhas:**")
        for f in failures:
            report(f"- {f}")
        return 1
    report("Tudo conferido sem falhas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
