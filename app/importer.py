"""Importa a configuração que o cliente já tem (texto do `/export` do MikroTik RouterOS v7) para o modelo do ConfigRack.

Só lê texto colado pelo usuário: não conecta no equipamento e não guarda nada. Devolve um rascunho de topologia (o
usuário confere no editor, valida e salva) e recomendações tiradas do que o export mostra ou deixa de mostrar.

O export só lista o que difere do padrão de fábrica. Por isso a ausência de uma linha (ex.: `/ip service set telnet
disabled=yes`) quer dizer que o valor padrão está valendo. Os padrões citados abaixo são os do manual oficial do RouterOS.
"""
import ipaddress
import re
import shlex

from .models import NAME

# Padrão de fábrica: serviços ligados (https://help.mikrotik.com/docs/spaces/ROS/pages/103841820/Services)
INSECURE_SERVICES = {"telnet": "Telnet (senha em texto puro)", "ftp": "FTP (senha em texto puro)",
                     "www": "WebFig por HTTP (sem cifra)", "api": "API sem TLS"}
TIMEZONES = {"America/Fortaleza", "America/Sao_Paulo", "America/Manaus", "UTC"}


# Menus de primeiro nível do RouterOS que aparecem num export. Servem para reconhecer que o texto é mesmo do MikroTik.
MENUS = {"caps-man", "certificate", "console", "container", "disk", "file", "interface", "iot", "ip", "ipv6", "mpls", "port", "ppp",
         "queue", "radius", "routing", "snmp", "special-login", "system", "task", "tool", "user", "user-manager", "zerotier"}


def _e_export(text: str) -> bool:
    """Tem o cabeçalho "by RouterOS" ou ao menos um comando add/set dentro de um menu do RouterOS?"""
    if re.search(r"^#.*\bby RouterOS\b", text, re.MULTILINE):
        return True
    return any(verb in ("add", "set") and sec.startswith("/") and sec[1:].split(" ")[0].split("/")[0] in MENUS
               for sec, verb, _, _ in _lines(text))


def _vid(raw: str) -> int | None:
    """VLAN ID válido (1 a 4094, IEEE 802.1Q) ou None. Texto colado pode trazer qualquer coisa."""
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 4094 else None


def _lines(text: str):
    """Junta as continuações (`\\` no fim da linha) e devolve (seção, comando, {chave: valor})."""
    section, buf = "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.endswith("\\"):
            buf += line[:-1]
            continue
        line, buf = buf + line, ""
        if not line or line.startswith("#"):
            continue
        if line.startswith("/"):
            parts = line.split(" ", 1)
            # "/ip address add ..." em uma linha só: a seção são as palavras antes do verbo
            words = line.split()
            verbs = [i for i, w in enumerate(words) if w in ("add", "set")]
            if verbs:
                section, line = " ".join(words[:verbs[0]]), " ".join(words[verbs[0]:])
            else:
                section = parts[0] if len(parts) == 1 else line
                continue
        try:
            tokens = shlex.split(line)
        except ValueError:
            continue  # aspas desbalanceadas: ignora a linha em vez de adivinhar
        if not tokens:
            continue
        kv = dict(t.split("=", 1) for t in tokens[1:] if "=" in t)
        yield section, tokens[0], kv, [t for t in tokens[1:] if "=" not in t]


# Campos que não estreitam uma regra de firewall. Qualquer outro (estado, origem, porta...) faz ela pegar só parte do tráfego.
_NAO_FILTRA = {"action", "chain", "comment", "disabled", "log", "log-prefix", "in-interface", "in-interface-list"}


def _fecha_wan(kv: dict, wan_ifs: set) -> bool:
    """A regra de drop da input barra tudo o que chega pela WAN? Desligada ou parcial não conta como proteção."""
    if kv.get("disabled") == "yes" or set(kv) - _NAO_FILTRA:
        return False
    lista, iface = kv.get("in-interface-list"), kv.get("in-interface")
    if lista and not (lista == "WAN" or (lista.startswith("!") and lista != "!WAN")):
        return False
    return not iface or iface in wan_ifs or (iface.startswith("!") and iface[1:] not in wan_ifs)


def _port(iface: str) -> int | None:
    m = re.fullmatch(r"ether(\d+)", iface)
    return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 48 else None


def _vlan_name(raw: str, vid: int) -> str:
    name = re.sub(r"[^A-Z0-9_]", "_", raw.upper())[:32].strip("_") or f"VLAN{vid}"
    return name if NAME.fullmatch(name) else f"VLAN{vid}"


def parse_mikrotik(text: str) -> dict:
    # O que falta no export vira recomendação (padrão de fábrica). Num arquivo que não é export, isso seria alerta falso.
    if not _e_export(text):
        raise ValueError("o texto não é um export do RouterOS")
    hostname, tz = "", "UTC"
    vlan_if = {}          # nome da interface vlan -> (id, comentário)
    addr = {}             # interface -> ip_interface
    dhcp_ifs, wan_ifs = set(), set()
    pvid, tagged, untagged, in_bridge = {}, {}, {}, set()
    services_off, input_drops, dns_remote, mac_restricted = set(), [], False, False
    ignored = []

    for sec, verb, kv, flags in _lines(text):
        if sec == "/system identity" and verb == "set":
            hostname = kv.get("name", hostname)
        elif sec == "/system clock" and verb == "set":
            tz = kv.get("time-zone-name", tz)
        elif sec == "/interface vlan" and verb == "add" and "vlan-id" in kv:
            if (vid := _vid(kv["vlan-id"])) is None:
                ignored.append(f"vlan-id inválido (use 1 a 4094): {kv['vlan-id'][:16]}")
            else:
                vlan_if[kv.get("name", "")] = (vid, kv.get("comment", ""))
        elif sec == "/ip address" and verb == "add" and "address" in kv:
            try:
                addr[kv.get("interface", "")] = ipaddress.ip_interface(kv["address"])
            except ValueError:
                ignored.append(f"endereço inválido: {kv['address']}")
        elif sec == "/ip dhcp-server" and verb == "add":
            dhcp_ifs.add(kv.get("interface", ""))
        elif sec == "/ip dhcp-client" and verb == "add":
            wan_ifs.add(kv.get("interface", ""))
        elif sec == "/interface list member" and verb == "add" and kv.get("list") == "WAN":
            wan_ifs.add(kv.get("interface", ""))
        elif sec == "/interface bridge port" and verb == "add":
            n = _port(kv.get("interface", ""))
            if n:
                in_bridge.add(n)
                if kv.get("pvid", "1") != "1":
                    if (vid := _vid(kv["pvid"])) is None:
                        ignored.append(f"ether{n}: pvid inválido (use 1 a 4094): {kv['pvid'][:16]}")
                    else:
                        pvid[n] = vid
        elif sec == "/interface bridge vlan" and verb == "add":
            ids = [v for x in kv.get("vlan-ids", "").split(",") if (v := _vid(x)) is not None]
            for key, dest in (("tagged", tagged), ("untagged", untagged)):
                for iface in kv.get(key, "").split(","):
                    n = _port(iface)
                    if n:
                        dest.setdefault(n, set()).update(ids)
        elif sec == "/ip service" and verb == "set":
            if kv.get("disabled") == "yes":
                services_off.update(f for f in flags if f in INSECURE_SERVICES)
        elif sec == "/ip firewall filter" and verb == "add":
            if kv.get("chain") == "input" and kv.get("action") == "drop":
                input_drops.append(kv)  # avaliadas no fim, quando já se sabe quais portas são WAN
        elif sec == "/ip dns" and verb == "set":
            dns_remote = kv.get("allow-remote-requests") == "yes"
        elif sec == "/tool mac-server" and verb == "set":
            mac_restricted = kv.get("allowed-interface-list", "all") != "all"

    recs = []
    vlans = []
    for iface, (vid, comment) in sorted(vlan_if.items(), key=lambda x: x[1][0]):
        ip = addr.get(iface)
        if not ip or ip.version != 4:
            ignored.append(f"VLAN {vid} sem endereço IPv4: fora da topologia")
            continue
        dhcp = iface in dhcp_ifs
        if dhcp and ip.network.prefixlen != 24:
            dhcp = False
            ignored.append(f"VLAN {vid}: DHCP em /{ip.network.prefixlen} não é suportado pelo ConfigRack (só /24); importada sem DHCP")
        vlans.append({"id": vid, "name": _vlan_name(comment or iface, vid), "subnet": str(ip.network),
                      "gateway": str(ip.ip), "dhcp": dhcp, "is_mgmt": False, "zone": None})
    known = {v["id"] for v in vlans}

    ports = []
    numbers = sorted({n for i in wan_ifs if (n := _port(i))} | in_bridge | set(tagged) | set(untagged))
    for n in numbers:
        if f"ether{n}" in wan_ifs:
            ports.append({"number": n, "role": "wan", "access_vlan": None, "trunk_vlans": []})
        elif tagged.get(n):
            ports.append({"number": n, "role": "trunk", "access_vlan": None, "trunk_vlans": sorted(tagged[n] & known)})
        elif (vid := pvid.get(n) or next(iter(untagged.get(n, ())), None)) in known:
            ports.append({"number": n, "role": "access", "access_vlan": vid, "trunk_vlans": []})
        else:
            ports.append({"number": n, "role": "disabled", "access_vlan": None, "trunk_vlans": []})
            recs.append({"level": "info", "message": f"ether{n} não tem VLAN definida no export: importada como desativada. Confira."})

    for svc, why in INSECURE_SERVICES.items():
        if svc not in services_off:
            recs.append({"level": "warning", "message": f"Serviço {svc} ligado (padrão de fábrica): {why}. Desligue em /ip service."})
    if not any(_fecha_wan(kv, wan_ifs) for kv in input_drops):
        recs.append({"level": "warning", "message": "Sem regra de drop na chain input que feche a WAN: o roteador aceita acesso de qualquer origem, inclusive da internet."})
    if dns_remote:
        recs.append({"level": "warning", "message": "DNS com allow-remote-requests=yes: sem filtro na WAN vira resolvedor aberto (usado em ataques de amplificação)."})
    if not mac_restricted:
        recs.append({"level": "warning", "message": "MAC server/Winbox por MAC liberado em todas as interfaces (padrão). Restrinja a uma interface list da LAN."})
    if not wan_ifs:
        recs.append({"level": "info", "message": "Nenhuma WAN identificada (dhcp-client ou interface list WAN). Marque a porta WAN no editor."})
    recs.append({"level": "info", "message": "Marque a VLAN de gerência no editor: o export não diz qual é."})

    host = re.sub(r"[^A-Za-z0-9-]", "-", hostname).strip("-")[:63] or "importado"
    cfg = {"hostname": host, "timezone": tz if tz in TIMEZONES else "UTC", "admin_user": "admin",
           "vlans": vlans, "ports": ports, "isolate_vlans": False}
    return {"config": cfg, "recommendations": recs, "ignored": ignored}
