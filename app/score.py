"""Score de hardening (0 a 100) e relatório do Auditor de Infraestrutura.

Regra do projeto: nenhum critério inventado. Cada critério abaixo vem de uma checagem que o sistema já faz
(`sanity()`), de uma garantia do modelo de dados ou de uma limitação declarada pelos drivers (META). Os pesos são a
uma proposta inicial e ficam todos aqui, num lugar só, para serem ajustados.

Cada critério devolve um estado:
- "ok": atendido, soma o peso;
- "falha": não atendido, não soma;
- "nao_avaliado": o sistema não tem como medir (ex.: portas sem uso, que nenhum driver desliga). Não soma nem desconta:
  o peso sai do total. Por isso o score é proporcional: 100 * pontos obtidos / pontos avaliados.

O score mede a configuração planejada, não o equipamento. Não substitui uma auditoria do equipamento real.
"""
import ipaddress

from .drivers import DRIVERS
from .models import Config

WEIGHTS = {
    "mgmt_vlan": 20,
    "admin_access_by_source": 15,
    "inter_vlan_isolation": 20,
    "no_secret_in_script": 10,
    "no_overlap": 10,
    "gateway_out_of_pool": 10,
    "single_wan": 5,
    "unused_ports_off": 10,
}


def _item(key: str, title: str, status: str, reason: str, source: str) -> dict:
    return {"id": key, "title": title, "weight": WEIGHTS[key], "status": status, "reason": reason, "source": source}


def score(cfg: Config, vendor: str | None = None) -> dict:
    meta = DRIVERS[vendor].META if vendor else None
    items = []

    mgmt = [v for v in cfg.vlans if v.is_mgmt]
    if len(mgmt) == 1:
        m = mgmt[0].id
        on_port = any((p.role == "access" and p.access_vlan == m) or (p.role == "trunk" and m in p.trunk_vlans) for p in cfg.ports)
        st, why = ("ok", f"VLAN {m} é a gerência e está em pelo menos uma porta") if on_port else \
            ("falha", f"VLAN de gerência {m} não está em nenhuma porta (risco de perder o acesso)")
    else:
        st, why = "falha", ("nenhuma VLAN marcada como gerência" if not mgmt else "mais de uma VLAN marcada como gerência")
    items.append(_item("mgmt_vlan", "Existe uma VLAN de gerência, única e presente em alguma porta", st, why, "validação da topologia"))

    title = "Acesso administrativo (SSH/Winbox) restrito à sub-rede de gerência"
    if not meta:
        items.append(_item("admin_access_by_source", title, "nao_avaliado", "escolha o fabricante: depende do que o script gera", "características do fabricante"))
    elif not mgmt:
        items.append(_item("admin_access_by_source", title, "falha", "sem VLAN de gerência não há o que restringir", "características do fabricante"))
    elif meta.get("restricts_admin_by_source"):
        items.append(_item("admin_access_by_source", title, "ok", f"o script {meta['name']} limita o acesso à sub-rede {mgmt[0].subnet}", f"script {meta['name']}"))
    else:
        items.append(_item("admin_access_by_source", title, "falha",
                           f"o script {meta['name']} não restringe o acesso por origem", f"script {meta['name']}"))

    title = "Isolamento entre VLANs (firewall de filtro)"
    if not cfg.isolate_vlans:
        items.append(_item("inter_vlan_isolation", title, "falha",
                           "a topologia não pede isolamento: as VLANs se alcançam pelo roteamento", "topologia (isolate_vlans)"))
    elif not meta:
        items.append(_item("inter_vlan_isolation", title, "nao_avaliado", "escolha o fabricante: depende do que o script gera", "características do fabricante"))
    elif meta.get("isolates_vlans"):
        items.append(_item("inter_vlan_isolation", title, "ok",
                           f"o script {meta['name']} bloqueia o tráfego entre VLANs (a gerência alcança todas)", f"script {meta['name']}"))
    else:
        items.append(_item("inter_vlan_isolation", title, "falha",
                           f"o script {meta['name']} não gera firewall entre VLANs", f"script {meta['name']}"))

    items.append(_item("no_secret_in_script", "Usuário administrador sem senha no script", "ok",
                       "a topologia não tem campo de senha e nenhum script gera senha", "modelo de dados"))

    nets = [(v.id, ipaddress.ip_network(v.subnet)) for v in cfg.vlans]
    overlaps = [f"{a} e {b}" for i, (a, na) in enumerate(nets) for b, nb in nets[i + 1:] if na.overlaps(nb)]
    items.append(_item("no_overlap", "Sem sub-redes sobrepostas", "falha" if overlaps else "ok",
                       f"VLANs sobrepostas: {'; '.join(overlaps)}" if overlaps else "nenhuma sobreposição", "validação da topologia"))

    in_pool = [v.id for v in cfg.vlans if v.dhcp and 100 <= int(v.gateway.rsplit(".", 1)[1]) <= 200]
    items.append(_item("gateway_out_of_pool", "Gateway fora do pool DHCP", "falha" if in_pool else "ok",
                       f"gateway dentro do pool .100-.200 nas VLANs {in_pool}" if in_pool else "nenhum gateway dentro do pool", "validação da topologia"))

    wans = sum(p.role == "wan" for p in cfg.ports)
    items.append(_item("single_wan", "Uma única porta WAN", "ok" if wans == 1 else "falha",
                       "uma WAN" if wans == 1 else f"{wans} portas WAN", "validação da topologia"))

    # Conferido no código dos drivers: porta "desativada" só fica sem configuração (fora da bridge); nenhum driver a
    # desliga. Desligar exige conferir o comando na documentação oficial de cada vendor antes.
    items.append(_item("unused_ports_off", "Portas sem uso desligadas", "nao_avaliado",
                       "o script deixa as portas sem uso fora da bridge, mas não as desliga",
                       "scripts gerados"))

    evaluated = sum(i["weight"] for i in items if i["status"] != "nao_avaliado")
    earned = sum(i["weight"] for i in items if i["status"] == "ok")
    return {
        "score": round(100 * earned / evaluated) if evaluated else None,
        "earned": earned, "evaluated": evaluated,
        "not_evaluated": sum(i["weight"] for i in items if i["status"] == "nao_avaliado"),
        "vendor": vendor, "items": items,
    }
