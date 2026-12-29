"""Compara a configuração em uso (texto do `/export` do MikroTik) com o script que o ConfigRack gera, antes de aplicar.

Lê o próprio script gerado, linha a linha, e procura cada item no export. Não conecta no equipamento e não guarda o texto.
O script só usa add e set: ele cria e altera, nunca remove. Por isso existe o grupo "fica" (o que continua no equipamento
fora do plano) e o grupo "conflito" (o add de algo que já existe dá erro, e o /import para no primeiro erro).
"""
import ipaddress
import re

from .drivers import mikrotik
from .importer import _e_export, _lines
from .models import Config

STATUS = ("conflito", "atencao", "altera", "cria", "igual", "fica")

# Valor que está valendo quando o export não mostra a propriedade (o export só lista o que difere do padrão)
PADRAO = {"disabled": "no", "address": "", "time-zone-autodetect": "yes"}
PROP = {"disabled": "desligado", "address": "acesso permitido a partir de", "name": "nome",
        "time-zone-name": "fuso horário", "time-zone-autodetect": "fuso horário automático"}
ROTULO = {"/interface bridge": "Bridge", "/interface vlan": "Interface VLAN", "/interface bridge port": "Porta na bridge",
          "/interface bridge vlan": "VLAN na bridge", "/ip address": "Endereço IP", "/ip pool": "Faixa de IPs",
          "/ip dhcp-server": "Servidor DHCP", "/ip dhcp-server network": "Rede do DHCP", "/interface list": "Lista de interfaces",
          "/interface list member": "Membro da lista", "/ip dhcp-client": "Cliente DHCP (WAN)", "/ip firewall nat": "Regra de NAT",
          "/ip firewall filter": "Regra de firewall"}


def _estado(text: str):
    adds, sets, renomeadas = {}, {}, {}
    for sec, verb, kv, flags in _lines(text):
        if verb == "add":
            adds.setdefault(sec, []).append(kv)
        elif verb == "set":
            if sec == "/interface ethernet" and kv.get("name") and kv.get("default-name", kv["name"]) != kv["name"]:
                renomeadas[kv["default-name"]] = kv["name"]
            for nome in (flags[0].split(",") if flags else [""]):
                sets.setdefault((sec, nome), {}).update(kv)
    return adds, sets, renomeadas


def _plano(cfg: Config):
    """Comandos do script gerado. As linhas `:if`/`:do` trazem o comando entre chaves."""
    texto = "\n".join(m.group(1) if ln.startswith(":") and (m := re.search(r"\{\s*(/[^}]*?)\s*\}", ln)) else ln
                      for ln in mikrotik.generate(cfg).splitlines())
    return list(_lines(texto))


def _vids(raw: str) -> set:
    out = set()
    for parte in raw.split(","):
        m = re.fullmatch(r"(\d{1,4})(?:-(\d{1,4}))?", parte.strip())
        if m:
            out |= set(range(int(m.group(1)), min(int(m.group(2) or m.group(1)), 4094) + 1))
    return out


def _ip(raw: str):
    try:
        ip = ipaddress.ip_interface(raw)
        return ip if ip.version == 4 else None
    except ValueError:
        return None


def _resumo(sec: str, kv: dict) -> str:
    """Um item em poucas palavras: só os campos que o script também usa, para não repetir o export inteiro."""
    if sec == "/interface bridge port":
        s = f"{kv.get('interface', '?')} em {kv.get('bridge', '?')}, pvid {kv.get('pvid', '1')}"
    elif sec == "/interface bridge vlan":
        s = f"VLAN {kv.get('vlan-ids', '?')} em {kv.get('bridge', '?')}"
    elif sec == "/interface vlan":
        s = f"{kv.get('name', '?')} (ID {kv.get('vlan-id', '?')}) em {kv.get('interface', '?')}"
    elif sec == "/ip address":
        s = f"{kv.get('address', '?')} em {kv.get('interface', '?')}"
    elif sec == "/ip pool":
        s = f"{kv.get('name', '?')}: {kv.get('ranges', '?')}"
    elif sec == "/ip dhcp-server":
        s = f"{kv.get('name', '?')} em {kv.get('interface', '?')}"
    elif sec == "/ip dhcp-server network":
        s = f"{kv.get('address', '?')}, gateway {kv.get('gateway', '?')}"
    elif sec == "/interface list member":
        s = f"{kv.get('interface', '?')} em {kv.get('list', '?')}"
    elif sec == "/ip dhcp-client":
        s = kv.get("interface", "?")
    elif sec in ("/ip firewall nat", "/ip firewall filter"):
        s = f"{kv.get('chain', '?')} {kv.get('action', 'accept')}" + (f" ({kv['comment']})" if kv.get("comment") else "")
    else:
        s = kv.get("name", "?")
    return s[:120]


def _mesmo(sec: str, novo: dict, atual: dict) -> bool:
    """O RouterOS trataria `novo` como repetição de `atual`?"""
    if sec == "/interface bridge port":
        return novo["interface"] == atual.get("interface")
    if sec == "/interface bridge vlan":
        return novo["bridge"] == atual.get("bridge") and bool(_vids(novo["vlan-ids"]) & _vids(atual.get("vlan-ids", "")))
    if sec in ("/ip address", "/interface list member"):
        campos = ("address", "interface") if sec == "/ip address" else ("list", "interface")
        return all(novo[c] == atual.get(c) for c in campos)
    if sec == "/ip dhcp-server":
        return novo["name"] == atual.get("name") or novo["interface"] == atual.get("interface")
    if sec == "/ip dhcp-server network":
        return novo["address"] == atual.get("address")
    if sec in ("/ip pool", "/interface list"):
        return novo["name"] == atual.get("name")
    return False


def compare_mikrotik(cfg: Config, text: str) -> dict:
    if not _e_export(text):
        raise ValueError("o texto não é um export do RouterOS")
    adds, sets, renomeadas = _estado(text)
    itens, usados = [], set()

    def item(status, titulo, detalhe=""):
        itens.append({"status": status, "title": titulo, "detail": detalhe})

    # Nome de interface é único no equipamento inteiro (bridge, vlan, bonding, wireguard...), não só dentro do menu
    nomes = {kv["name"]: (sec, kv) for sec, lista in adds.items() if sec.startswith("/interface ") and sec != "/interface list"
             for kv in lista if "name" in kv}
    portas = {f"ether{p.number}" for p in cfg.ports if p.role != "disabled"}
    for antiga, nova in sorted(renomeadas.items()):
        if antiga in portas:
            item("conflito", f"Porta {antiga}", f"No equipamento ela se chama {nova[:40]}. O script usa o nome {antiga} e não a encontra.")

    for sec, verb, kv, flags in _plano(cfg):
        if verb == "set":
            if sec == "/interface bridge":
                continue  # só liga o vlan-filtering da bridge que o próprio script cria
            for nome in (flags[0].split(",") if flags else [""]):
                atual = sets.get((sec, nome), {})
                for prop, novo in kv.items():
                    agora = atual.get(prop, PADRAO.get(prop))
                    titulo = f"Serviço {nome}: {PROP[prop]}" if sec == "/ip service" else f"Equipamento: {PROP[prop]}"
                    if prop == "address" and agora == "":
                        agora = "qualquer origem"
                    sim = {"yes": "sim", "no": "não"}
                    if agora == novo:
                        item("igual", titulo, sim.get(novo, novo))
                    else:
                        item("altera", titulo, f"{sim.get(agora, agora) if agora is not None else 'padrão de fábrica'} → {sim.get(novo, novo)}"[:200])
            continue
        if verb != "add":
            continue
        rotulo, novo = ROTULO[sec], _resumo(sec, kv)
        lista = adds.get(sec, [])

        if sec == "/ip dhcp-client":  # o script só adiciona se a porta ainda não tiver
            achado = next((a for a in lista if a.get("interface") == kv["interface"]), None)
            usados.update({id(achado)} if achado else ())
            item("igual" if achado else "cria", f"{rotulo}: {novo}", "Já existe. O script mantém o que está lá." if achado else "")
            continue
        if sec in ("/ip firewall nat", "/ip firewall filter"):  # regra repetida é aceita pelo RouterOS: vira duplicata
            chave = {k: v for k, v in kv.items() if k != "comment"}
            achado = next((a for a in lista if {k: v for k, v in a.items() if k != "comment"} == chave), None)
            usados.update({id(achado)} if achado else ())
            item("atencao" if achado else "cria", f"{rotulo}: {novo}", "Já existe uma igual. O script adiciona outra, repetida." if achado else "")
            continue

        if sec in ("/interface bridge", "/interface vlan"):
            dono = nomes.get(kv["name"])
            iguais = [dono] if dono else []
        else:
            iguais = [(sec, a) for a in lista if _mesmo(sec, kv, a)]
        if iguais:
            usados.update(id(a) for _, a in iguais)
            agora = "; ".join(_resumo(s, a) for s, a in iguais[:3])
            item("conflito", f"{rotulo}: {novo}", "Já existe igual no equipamento." if agora == novo else f"Já existe: {agora}.")
        else:
            item("cria", f"{rotulo}: {novo}")

        # Não impede o import, mas o resultado provavelmente não é o que se quer
        if sec == "/interface vlan":
            for a in lista:
                if a.get("vlan-id") == kv["vlan-id"] and a.get("name") != kv["name"]:
                    item("atencao", f"VLAN {kv['vlan-id']} já existe com outro nome",
                         f"{_resumo(sec, a)}. O script cria {kv['name']} à parte, e as duas ficam no equipamento.")
        if sec == "/ip address":
            rede = _ip(kv["address"]).network
            for a in lista:
                if a.get("interface") != kv["interface"] and (o := _ip(a.get("address", ""))) and o.network.overlaps(rede):
                    item("atencao", f"Sub-rede {rede} já está em uso", f"{_resumo(sec, a)}. A mesma rede em duas interfaces confunde o roteamento.")

    for p in cfg.ports:
        if p.role == "wan":
            for a in adds.get("/interface bridge port", []):
                if a.get("interface") == f"ether{p.number}":
                    usados.add(id(a))
                    item("atencao", f"ether{p.number} é a WAN no plano, mas hoje está numa bridge",
                         f"{_resumo('/interface bridge port', a)}. O script não a tira de lá.")

    if cfg.isolate_vlans:
        antes = [a for a in adds.get("/ip firewall filter", []) if a.get("chain") == "forward" and a.get("disabled") != "yes"]
        if antes:
            item("atencao", f"Regras de forward que já existem: {len(antes)}",
                 "As regras de isolamento entram depois delas. Um accept amplo antes pode anular o isolamento.")

    for sec in ("/interface bridge", "/interface vlan", "/interface bridge port", "/interface bridge vlan", "/ip address",
                "/ip dhcp-server", "/ip dhcp-client", "/ip firewall nat", "/ip firewall filter"):
        for a in adds.get(sec, []):
            if id(a) not in usados:
                item("fica", f"{ROTULO[sec]}: {_resumo(sec, a)}")

    itens.sort(key=lambda i: STATUS.index(i["status"]))
    return {"items": itens, "counts": {s: sum(i["status"] == s for i in itens) for s in STATUS}}
