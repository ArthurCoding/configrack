"""Confere app/compare.py contra um RouterOS de verdade (chamado por chr_lab.sh).

    antes <export>    # C1: CHR limpo: a comparação não prevê conflito (e o /import em seguida funciona)
    depois <export>   # C2: já aplicado: tudo o que foi criado vira conflito ou regra repetida, e nada fica para alterar
    repetir           # imprime um .rsc que repete, um a um, cada add que a comparação chama de conflito
    confere <saida>   # C3: o RouterOS recusou todos eles
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.compare import _plano, compare_mikrotik  # noqa: E402
from app.models import Config  # noqa: E402

topo = json.load(open("lab/mikrotik-chr/topologia-lab.json"))
topo["isolate_vlans"] = True
cfg = Config(**topo)
ACEITA_REPETIR = {"/ip firewall nat", "/ip firewall filter", "/ip dhcp-client"}
adds = [(sec, kv) for sec, verb, kv, _ in _plano(cfg) if verb == "add" and sec not in ACEITA_REPETIR]


def fim(ok: bool, msg: str):
    print(("✅ " if ok else "❌ ") + msg)
    sys.exit(0 if ok else 1)


modo = sys.argv[1]
if modo in ("antes", "depois"):
    r = compare_mikrotik(cfg, open(sys.argv[2], encoding="utf-8", errors="replace").read())
    ruins = [i for i in r["items"] if i["status"] in (("conflito",) if modo == "antes" else ("altera", "cria", "fica"))]
    if modo == "antes":
        fim(not ruins, f"C1 export do CHR limpo: nenhum conflito previsto {r['counts']} {ruins or ''}")
    fim(not ruins and r["counts"]["conflito"] == len(adds), f"C2 export depois de aplicar: {r['counts']} (esperados {len(adds)} conflitos) {ruins or ''}")
elif modo == "repetir":
    for n, (sec, kv) in enumerate(adds):
        cmd = f"{sec} add " + " ".join(f'{k}="{v}"' for k, v in kv.items())
        print(f':do {{ {cmd}; :put "PASSOU|{n}|" }} on-error={{ :put "RECUSOU|{n}|" }}')
elif modo == "confere":
    saida = open(sys.argv[2], encoding="utf-8", errors="replace").read()
    recusou = {int(n) for n in re.findall(r"RECUSOU\|(\d+)\|", saida)}
    faltam = [f"{adds[n][0]} {adds[n][1]}" for n in range(len(adds)) if n not in recusou]
    fim(not faltam, f"C3 o RouterOS recusou {len(recusou)} de {len(adds)} itens repetidos {faltam or ''}")
