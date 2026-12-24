"""Relatório exportável do Auditor de Infraestrutura: um arquivo HTML único, para abrir, imprimir ou salvar em PDF.

Reúne o que o sistema já calcula, sem critério novo: validação (sanity), score de hardening (score.py) para cada
vendor e o que cada driver declara que não gera. Todo texto passa por html.escape. O arquivo é baixado, não
servido como página do app; por isso o estilo vai embutido e não há nenhum script.
"""
import hashlib
import json
from datetime import datetime, timezone
from html import escape

from .drivers import DRIVERS
from .models import Config, sanity
from .score import score

STATUS = {"ok": ("Atendido", "ok"), "falha": ("Não atendido", "bad"), "nao_avaliado": ("Não avaliado", "na")}
LEVEL = {"error": ("Erro", "bad"), "warning": ("Aviso", "warn"), "info": ("Informação", "na")}
IN_VM = '<br><span class="mut">testado em VM</span>'
ROLE = {"wan": "WAN", "access": "Acesso", "trunk": "Tronco", "disabled": "Desativada"}

# Símbolo do ConfigRack (o mesmo de static/logo-mark.svg): vai embutido porque o relatório é um arquivo só, sem recurso externo.
LOGO = ('<svg class="logo" viewBox="0 0 32 32" width="30" height="30" aria-hidden="true"><rect width="32" height="32" rx="6" fill="#1746C7"/>'
        '<g transform="translate(16 16) scale(0.8) translate(-16 -16)"><g fill="none" stroke="#FFFFFF" stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round"><path d="M16 4.6 4.6 16 16 27.4 27.4 16z"/><path d="M4.6 16C10 8.5 12.5 12 16 16s6 7.5 11.4 0"/></g>'
        '<g fill="#FFFFFF"><circle cx="16" cy="4.6" r="3.1"/><circle cx="27.4" cy="16" r="3.1"/><circle cx="16" cy="27.4" r="3.1"/><circle cx="4.6" cy="16" r="3.1"/></g></g></svg>')

CSS = """
:root{color-scheme:light;--ink:#1d2330;--mut:#5b6474;--line:#d9dee7;--ok:#1d7a46;--bad:#b42318;--warn:#9a6700;--na:#475467}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:960px;margin:0 auto;padding:32px 20px 48px}
.marca{display:flex;align-items:center;gap:10px;font-size:18px;font-weight:600;padding-bottom:16px;margin-bottom:24px;border-bottom:3px solid #1746C7}
.logo{print-color-adjust:exact;-webkit-print-color-adjust:exact}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px;padding-bottom:4px;border-bottom:2px solid var(--ink)}
h3{font-size:15px;margin:20px 0 6px}p{margin:6px 0}.mut{color:var(--mut)}code{font-size:12px;word-break:break-all}
table{width:100%;border-collapse:collapse;margin:8px 0}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}
.num{font-variant-numeric:tabular-nums;font-weight:700;font-size:18px}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid currentColor;white-space:nowrap}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}.na{color:var(--na)}
.box{border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:12px 0}
ul{margin:4px 0;padding-left:20px}section{break-inside:avoid-page}
@media print{main{padding:0}h2{break-after:avoid}}
"""


def fingerprint(cfg: Config) -> str:
    """SHA-256 do JSON canônico da topologia: prova qual topologia foi auditada (compare com o JSON exportado)."""
    canon = json.dumps(cfg.model_dump(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def _e(v) -> str:
    return escape(str(v), quote=True)


def _tag(label: str, cls: str) -> str:
    return f'<span class="tag {cls}">{_e(label)}</span>'


def _items(items: list[dict]) -> str:
    rows = "".join(
        f"<tr><td>{_tag(*STATUS[i['status']])}</td><td>{_e(i['weight'])}</td>"
        f"<td><b>{_e(i['title'])}</b><br><span class=\"mut\">{_e(i['reason'])}. Fonte: {_e(i['source'])}.</span></td></tr>"
        for i in items)
    return f"<table><thead><tr><th>Situação</th><th>Peso</th><th>Critério</th></tr></thead><tbody>{rows}</tbody></table>"


def _list(title: str, values) -> str:
    if not values:
        return ""
    return f"<h3>{_e(title)}</h3><ul>{''.join(f'<li>{_e(v)}</li>' for v in values)}</ul>"


def build_report(cfg: Config, username: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    issues = sanity(cfg)
    errors = sum(i["level"] == "error" for i in issues)
    neutral = score(cfg)
    per_vendor = [(d.META, score(cfg, vid)) for vid, d in DRIVERS.items()]

    verdict = _tag("Aprovada", "ok") if not errors else _tag(f"Reprovada ({errors} erro{'s' if errors > 1 else ''})", "bad")
    found = "".join(f"<li>{_tag(*LEVEL[i['level']])} {_e(i['message'])}</li>" for i in issues)
    validation = f"<ul>{found}</ul>" if issues else '<p class="ok">Nenhum problema encontrado.</p>'

    summary = "".join(
        f"<tr><td>{_e(m['name'])}<br><span class=\"mut\">{_e(m['version'])}</span></td>"
        f"<td class=\"num\" data-vendor=\"{_e(m['id'])}\">{_e(s['score'] if s['score'] is not None else '—')}</td>"
        f"<td>{_e(s['earned'])} de {_e(s['evaluated'])}</td><td>{_e(s['not_evaluated'])}</td>"
        f"<td>{_tag('não', 'warn') if not m.get('tested_on_hardware') else _tag('sim', 'ok')}"
        f"{IN_VM if m.get('lab') else ''}</td></tr>"
        for m, s in per_vendor)

    vlans = "".join(
        f"<tr><td>{_e(v.id)}</td><td>{_e(v.name)}{' ' + _tag('gerência', 'na') if v.is_mgmt else ''}</td>"
        f"<td>{_e(v.subnet)}</td><td>{_e(v.gateway)}</td><td>{'sim' if v.dhcp else 'não'}</td><td>{_e(v.zone or '—')}</td></tr>"
        for v in cfg.vlans)
    ports = "".join(
        f"<tr><td>{_e(p.number)}</td><td>{_e(ROLE[p.role])}</td><td>"
        f"{_e(p.access_vlan) if p.role == 'access' else _e(', '.join(map(str, p.trunk_vlans))) if p.role == 'trunk' else '—'}</td></tr>"
        for p in sorted(cfg.ports, key=lambda p: p.number))

    details = "".join(
        f"<section><h3>{_e(m['name'])} — score {_e(s['score'] if s['score'] is not None else '—')}</h3>{_items(s['items'])}"
        f"{_list('O que este driver não gera', m.get('unsupported'))}"
        f"{_list('Itens não confirmados na documentação oficial', m.get('unverified'))}"
        f"{_list('Testes em laboratório (VM, não equivale a equipamento físico)', m.get('lab'))}</section>"
        for m, s in per_vendor)

    host = _e(cfg.hostname)
    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Relatório do auditor — {host}</title><style>{CSS}</style></head>
<body><main>
<div class="marca">{LOGO}ConfigRack</div>
<h1>Relatório do Auditor de Infraestrutura</h1>
<p class="mut">Topologia <b>{host}</b> · gerado em {_e(now.strftime('%d/%m/%Y %H:%M'))} UTC por {_e(username)}</p>
<div class="box"><p><b>O que este relatório mede:</b> a configuração planejada nesta topologia e o que cada driver gera a partir
dela, não o equipamento. Não substitui a auditoria do equipamento real. Critérios que o sistema não consegue medir aparecem
como “não avaliado” e saem do total, sem descontar.</p>
<p class="mut">Impressão digital da topologia (SHA-256 do JSON canônico): <code>{fingerprint(cfg)}</code></p></div>

<h2>Validação</h2>
<p>Situação: {verdict} <span class="mut">· erros bloqueiam a geração de qualquer script</span></p>
{validation}

<h2>Score de hardening por vendor</h2>
<table><thead><tr><th>Vendor</th><th>Score</th><th>Pontos</th><th>Não avaliados</th><th>Testado em equipamento</th></tr></thead>
<tbody>{summary}</tbody></table>
<p class="mut">Sem vendor escolhido: {_e(neutral['score'] if neutral['score'] is not None else '—')} de 100
({_e(neutral['earned'])} de {_e(neutral['evaluated'])} pontos avaliados). Score = 100 × pontos atendidos ÷ pontos avaliados.</p>

<h2>Topologia</h2>
<p>Hostname <b>{host}</b> · fuso {_e(cfg.timezone)} · usuário administrador <b>{_e(cfg.admin_user)}</b>
<span class="mut">(sem senha no script: a credencial é criada no equipamento)</span></p>
<h3>VLANs</h3>
<table><thead><tr><th>ID</th><th>Nome</th><th>Sub-rede</th><th>Gateway</th><th>DHCP</th><th>Zona</th></tr></thead><tbody>{vlans}</tbody></table>
<h3>Portas</h3>
<table><thead><tr><th>Porta</th><th>Função</th><th>VLAN(s)</th></tr></thead><tbody>{ports}</tbody></table>

<h2>Critérios por vendor</h2>
{details}
</main></body></html>
"""
