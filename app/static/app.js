"use strict";
// Regra de ouro desta tela: todo texto vindo da API entra como nó de texto (via h()), nunca como HTML interpretado.
// Sem scripts nem estilos inline: a política de conteúdo (CSP) do servidor os bloqueia.

const SVG = "http://www.w3.org/2000/svg";
const RANK = { viewer: 1, operator: 2, admin: 3 };
const PERFIL = { viewer: "leitor", operator: "operador", admin: "admin" };
const TIMEZONES = ["America/Fortaleza", "America/Sao_Paulo", "America/Manaus", "UTC"];
const ROLES = { wan: "WAN", access: "Acesso", trunk: "Tronco", disabled: "Desativada" };

const state = { role: null, user: "", cfg: example(), vendors: [], tab: "topo", msg: "", topoName: "", flash: "" };
const root = document.getElementById("app");

/* ---------- utilitários ---------- */
function h(tag, props = {}, ...kids) {
  const ns = tag.startsWith("svg:");
  const e = ns ? document.createElementNS(SVG, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.setAttribute("class", v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return e;
}
const svg = (tag, props, ...kids) => h("svg:" + tag, props, ...kids);
const can = (min) => RANK[state.role] >= RANK[min];
// replaceChildren converte null em o texto "null"; este auxiliar descarta os itens opcionais ausentes.
const put = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k != null && k !== false));
const fmtTime = (iso) => new Date(iso).toLocaleString("pt-BR");
const fmtWhen = (iso) => new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const fmtNum = (v, digits = 2) => v.toLocaleString("pt-BR", { maximumFractionDigits: digits });
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

function example() {
  return {
    hostname: "SW-CORE-01", timezone: "America/Fortaleza", admin_user: "admin", isolate_vlans: false,
    vlans: [
      { id: 10, name: "GERENCIA", subnet: "192.168.10.0/24", gateway: "192.168.10.1", dhcp: true, is_mgmt: true, zone: "" },
      { id: 20, name: "SERVIDORES", subnet: "192.168.20.0/24", gateway: "192.168.20.1", dhcp: true, is_mgmt: false, zone: "" },
      { id: 30, name: "WIFI_VISITANTES", subnet: "192.168.30.0/24", gateway: "192.168.30.1", dhcp: true, is_mgmt: false, zone: "" },
    ],
    ports: [
      { number: 1, role: "wan", access_vlan: "", trunk_vlans: "" },
      { number: 2, role: "access", access_vlan: 10, trunk_vlans: "" },
      { number: 3, role: "access", access_vlan: 20, trunk_vlans: "" },
      { number: 4, role: "access", access_vlan: 30, trunk_vlans: "" },
      { number: 5, role: "trunk", access_vlan: "", trunk_vlans: "10,20,30" },
    ],
  };
}

// Importar/abrir: copia só os campos conhecidos, com tamanho limitado. A validação de verdade é do servidor.
function fromConfig(c) {
  const s = (v, n) => String(v ?? "").slice(0, n);
  if (!c || typeof c !== "object" || !Array.isArray(c.vlans) || !Array.isArray(c.ports)) throw new Error("O arquivo não é uma topologia do ConfigRack.");
  if (c.vlans.length > 64 || c.ports.length > 48) throw new Error("Topologia grande demais (máximo de 64 VLANs e 48 portas).");
  return {
    hostname: s(c.hostname, 63), timezone: TIMEZONES.includes(c.timezone) ? c.timezone : TIMEZONES[0], admin_user: s(c.admin_user, 32), isolate_vlans: c.isolate_vlans === true,
    vlans: c.vlans.map((v) => ({ id: s(v.id, 4), name: s(v.name, 32), subnet: s(v.subnet, 18), gateway: s(v.gateway, 15), dhcp: v.dhcp !== false, is_mgmt: v.is_mgmt === true, zone: s(v.zone, 31) })),
    ports: c.ports.map((p) => ({
      number: s(p.number, 2), role: Object.hasOwn(ROLES, p.role) ? p.role : "disabled", access_vlan: s(p.access_vlan, 4),
      trunk_vlans: Array.isArray(p.trunk_vlans) ? p.trunk_vlans.slice(0, 64).map((x) => s(x, 4)).join(",") : "",
    })),
  };
}
const download = (name, text, type) => { const a = h("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name }); a.click(); URL.revokeObjectURL(a.href); };

const toInt = (v) => (v === "" || v == null ? null : Number.parseInt(v, 10));
function payload() {
  const c = state.cfg;
  return {
    hostname: c.hostname, timezone: c.timezone, admin_user: c.admin_user, isolate_vlans: !!c.isolate_vlans,
    vlans: c.vlans.map((v) => ({ id: toInt(v.id), name: v.name, subnet: v.subnet, gateway: v.gateway, dhcp: !!v.dhcp, is_mgmt: !!v.is_mgmt, zone: v.zone ? v.zone : null })),
    ports: c.ports.map((p) => ({
      number: toInt(p.number), role: p.role,
      access_vlan: p.role === "access" ? toInt(p.access_vlan) : null,
      trunk_vlans: p.role === "trunk" ? String(p.trunk_vlans).split(",").map((s) => s.trim()).filter(Boolean).map((s) => Number(s)) : [],
    })),
  };
}

async function api(path, opts = {}) {
  const init = { credentials: "same-origin", method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
  const r = await fetch(path, init);
  if (r.status === 401 && !path.startsWith("/auth/")) { state.role = null; state.msg = "Sessão expirada. Entre novamente."; render(); throw new Error("401"); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(new Error(errText(r, data)), { status: r.status });
  return data;
}

function errText(r, data) {
  if (r.status === 429) return `Muitas requisições. Tente de novo em ${r.headers.get("retry-after") || "alguns"} s.`;
  if (r.status === 403) return "Seu perfil não tem permissão para esta ação.";
  if (r.status === 413) return "Requisição grande demais.";
  const d = data && data.detail;
  if (Array.isArray(d)) return d.map((i) => i.message || `${(i.loc || []).slice(1).join(".")}: ${i.msg}`).join("\n");
  return typeof d === "string" ? d : "Falha inesperada.";
}

/* ---------- login ---------- */
function loginView() {
  const err = h("p", { class: "err", role: "alert" }, state.msg);
  const user = h("input", { id: "u", name: "username", autocomplete: "username", required: true });
  const pass = h("input", { id: "p", name: "password", type: "password", autocomplete: "current-password", required: true });
  const code = h("input", { id: "c", name: "totp", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6", pattern: "\\d{6}" });
  const form = h("form", { onsubmit: async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    try {
      const body = { username: user.value.trim(), password: pass.value };
      if (code.value) body.totp = code.value.trim();
      const out = await api("/auth/login", { method: "POST", body });
      pass.value = ""; state.role = out.role; state.msg = "";
      state.user = (await api("/auth/me")).username;
      state.vendors = await api("/vendors");
      render();
    } catch (e) { err.textContent = e.status === 401 ? "Usuário, senha ou código inválidos." : e.message; }
  } },
    h("label", { for: "u" }, "Usuário", user),
    h("label", { for: "p" }, "Senha", pass),
    h("label", { for: "c" }, "Código do autenticador", code, h("span", { class: "muted" }, "Em branco se a conta não usa autenticador.")),
    err, h("button", { class: "primary", type: "submit" }, "Entrar"));
  return h("div", { class: "login" }, brand("h1"), form,
    h("a", { href: "/static/demo-portas.html" }, "Ver o painel de portas com dados de exemplo"));
}

// Logo. alt vazio: o nome já vem escrito ao lado, o leitor de tela não repete.
const brand = (tag = "span") => h(tag, { class: "brand" },
  h("img", { src: "/static/logo-mark.svg", alt: "", width: "26", height: "26" }), "ConfigRack");

/* ---------- casca ---------- */
function shell() {
  // Agrupado pelo trabalho: montar a configuração, acompanhar a rede, administrar.
  const groups = [["Projeto", [["topo", "Topologia"], ["gerar", "Gerar configuração"]]],
    ["Rede", [["painel", "Painel"], ["telemetria", "Equipamentos"], ["soc", "Firewall"]]],
    ["Sistema", [...(can("admin") ? [["audit", "Auditoria"], ["usuarios", "Usuários"]] : []), ["conta", "Conta"]]]];
  const body = h("main", { id: "view" });
  const bar = h("header", { class: "side" },
    brand(),
    h("nav", { class: "tabs", role: "tablist", "aria-label": "Telas" }, groups.map(([title, tabs]) => [
      h("span", { class: "tabs-group", role: "presentation" }, title),
      tabs.map(([id, label]) => h("button", { class: "tab", role: "tab", "aria-selected": String(state.tab === id), onclick: () => { state.tab = id; render(); } }, label))]).flat(2)),
    h("div", { class: "who" }, h("span", {}, state.user), h("span", { class: "muted" }, PERFIL[state.role] || state.role),
      h("button", { class: "ghost", onclick: async () => { await api("/auth/logout", { method: "POST" }).catch(() => {}); state.role = null; state.msg = ""; render(); } }, "Sair")));
  root.replaceChildren(h("div", { class: "shell" }, bar, body));
  // No celular o menu rola de lado: a tela aberta fica sempre à vista. Rola só o menu, nunca a página.
  const tabs = bar.querySelector(".tabs"), atual = tabs.querySelector("[aria-selected=true]");
  if (atual) tabs.scrollLeft = atual.offsetLeft - (tabs.clientWidth - atual.offsetWidth) / 2;
  return body;
}

let aberto3d = null;  // vista 3D aberta: liberada ao redesenhar a tela, senão o contexto WebGL fica preso (BUG-007)

function render() {
  if (aberto3d) { aberto3d.destroy(); aberto3d = null; }
  undo.length = 0; dndMsg = "";  // abrir, importar, trocar de aba: as referências às portas deixam de valer
  if (!state.role) { root.replaceChildren(loginView()); return; }
  const body = shell();
  ({ topo: topoView, gerar: gerarView, painel: painelView, telemetria: telemetriaView, soc: socView, audit: auditView, usuarios: usersView, conta: contaView }[state.tab] || topoView)(body);
}

/* ---------- topologia ---------- */
// Cada VLAN tem a cor de um cabo, pela ordem na lista. A mesma cor marca a VLAN na tabela, na porta e no tronco.
const CABOS = 8;
const vlanCor = (id) => { const i = state.cfg.vlans.findIndex((v) => String(v.id).trim() === String(id).trim()); return i < 0 ? "vx" : `v${i % CABOS}`; };
const trunkIds = (p) => String(p.trunk_vlans ?? "").split(",").map((s) => s.trim()).filter(Boolean);

function topoView(body) {
  const front = h("div", { class: "front" });
  const result = h("div", { "aria-live": "polite" });
  const hint = h("p", { class: "muted dica", "aria-live": "polite" });  // uma linha só: a mensagem muda e a página não pula
  const lists = h("div", { class: "stack" });
  const back = h("button", { class: "ghost", onclick: () => {
    const last = undo.pop();
    if (!last) return;
    Object.assign(last.port, last.before);
    dndMsg = `Desfeito: porta ${last.port.number}.`; buildLists(); redraw();
  } }, "Desfazer");
  const redraw = () => {
    put(front, rack(() => { buildLists(); redraw(); }));
    hint.textContent = dndMsg || "Arraste a cor de uma VLAN até a porta, ou edite nas tabelas.";
    back.disabled = !undo.length;
  };
  const buildLists = () => put(lists, vlanList(redraw, buildLists), h("div", { class: "cols" }, portList(redraw, buildLists), deviceBox(redraw)));

  // Visão 3D só de leitura: fotografia do estado atual; para refletir edições, volte ao 2D e abra de novo.
  const vista = h("div", {}, front);
  let v3d = null;
  const btn3d = h("button", { class: "ghost", onclick: async () => {
    if (v3d) { v3d.destroy(); v3d = aberto3d = null; btn3d.textContent = "Ver em 3D"; put(vista, front); return; }
    btn3d.disabled = true;
    try {
      const m = await import("/static/view3d.js");
      v3d = aberto3d = m.abrir(vista, montarCena(state.cfg), corCss);
      if (v3d) btn3d.textContent = "Voltar ao 2D";
      else put(vista, h("p", { class: "muted" }, "Este navegador não tem suporte a 3D (WebGL). Mostrando o 2D."), front);
    } catch (e) { put(vista, h("p", { class: "issue error" }, "Não foi possível abrir o 3D: " + e.message), front); }
    btn3d.disabled = false;
  } }, "Ver em 3D");

  const validate = h("button", { class: "primary", onclick: async () => {
    put(result, h("p", { class: "muted" }, "Validando..."));
    try {
      const r = await api("/validate", { method: "POST", body: payload() });
      const items = r.issues.map((i) => h("li", { class: `issue ${i.level}` }, h("b", {}, { error: "Erro", warning: "Atenção", info: "Aviso" }[i.level] || i.level), i.message));
      if (r.ok) items.unshift(h("li", { class: "issue ok" }, h("b", {}, "Válida"), "Nenhum erro impede a geração."));
      put(result, h("ul", { class: "issues" }, items));
    } catch (e) { put(result, h("ul", { class: "issues" }, e.message.split("\n").map((m) => h("li", { class: "issue error" }, m)))); }
  } }, "Validar");

  buildLists(); redraw();
  body.append(h("h1", {}, "Topologia"), savedPanel(),
    h("section", { class: "stack-s" }, vista, hint, h("div", { class: "actions" }, validate,
      h("button", { onclick: () => { state.cfg = example(); state.topoName = ""; render(); } }, "Carregar exemplo"), btn3d, back), result),
    lists);
}

function deviceBox(redraw) {
  const field = (label, key, extra = {}) => h("label", {}, label, h("input", { value: state.cfg[key], ...extra, oninput: (e) => { state.cfg[key] = e.target.value; redraw(); } }));
  const tz = h("label", {}, "Fuso horário", h("select", { onchange: (e) => { state.cfg.timezone = e.target.value; } },
    TIMEZONES.map((z) => h("option", { value: z, selected: z === state.cfg.timezone }, z))));
  const iso = state.vendors.filter((v) => v.isolates_vlans).map((v) => v.name.split(" ")[0]);
  return h("section", { class: "stack-s" }, h("h2", {}, "Equipamento"),
    field("Hostname", "hostname", { maxlength: "63" }), tz,
    field("Usuário administrador", "admin_user", { maxlength: "32" }),
    h("p", { class: "muted small" }, "A senha é criada no próprio equipamento."),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!state.cfg.isolate_vlans, onchange: (e) => { state.cfg.isolate_vlans = e.target.checked; } }),
      "Isolar as VLANs entre si"),
    h("p", { class: "muted small" }, "A gerência continua alcançando todas.", iso.length ? ` Disponível em ${iso.join(", ")}.` : null));
}

/* ---------- visão 3D: descrição pura da cena (testável sem navegador) ---------- */
const corCss = (nome) => getComputedStyle(document.documentElement).getPropertyValue(nome).trim() || "#888";
const listaVlans = (v) => String(v ?? "").split(",").map((s) => parseInt(s, 10)).filter(Number.isInteger);

function montarCena(cfg) {
  const passo = 0.9, n = cfg.ports.length;
  const vlans = cfg.vlans.map((v, i) => ({ id: Number(v.id), nome: String(v.name || ""), mgmt: !!v.is_mgmt, z: -2 - i * 1.2 }));
  const portas = cfg.ports.map((p, i) => ({
    numero: Number(p.number), papel: p.role, x: (i - (n - 1) / 2) * passo,
    vlans: p.role === "access" ? listaVlans(p.access_vlan) : p.role === "trunk" ? listaVlans(p.trunk_vlans) : [],
  }));
  const existe = new Set(vlans.map((v) => v.id));
  const ligacoes = portas.flatMap((p) => p.vlans.filter((id) => existe.has(id)).map((id) => ({ porta: p.numero, vlan: id, papel: p.papel })));
  return {
    hostname: String(cfg.hostname || ""), largura: Math.max(n, 1) * passo, vlans, portas, ligacoes,
    resumo: `${cfg.hostname}: ${n} portas, ${vlans.length} VLANs, ${ligacoes.length} ligações entre portas e VLANs`,
  };
}

const thead = (...cols) => h("thead", {}, h("tr", {}, cols.map((t) => Array.isArray(t) ? h("th", { scope: "col", class: t[1] }, t[0]) : h("th", { scope: "col" }, t))));

function vlanList(redraw, rebuild) {
  const rows = state.cfg.vlans.map((v, i) => {
    const nome = () => `VLAN ${v.id || "nova"}`;
    const cell = (key, label, extra = {}) => h("td", {}, h("input", { value: v[key] ?? "", "aria-label": `${label} da ${nome()}`, ...extra,
      oninput: (e) => { v[key] = e.target.value; redraw(); }, onchange: () => { if (key === "id") { rebuild(); redraw(); } } }));
    const id = String(v.id).trim();
    return h("tr", {},
      h("td", { class: "c-cor" }, h("span", { class: `cabo ${id ? vlanCor(id) : "vx"}`, draggable: id ? "true" : null, title: id ? `Arraste até uma porta para colocá-la na VLAN ${id}` : null,
        ondragstart: (e) => { e.dataTransfer.setData("text/plain", id); e.dataTransfer.effectAllowed = "copy"; } })),
      cell("id", "ID", { inputmode: "numeric", class: "mono w-id" }), cell("name", "Nome", { maxlength: "32" }),
      cell("subnet", "Sub-rede", { class: "mono" }), cell("gateway", "Gateway", { class: "mono" }), cell("zone", "Zona", { maxlength: "31" }),
      h("td", { class: "c-mid" }, h("input", { type: "checkbox", checked: v.dhcp, "aria-label": `DHCP na ${nome()}`, onchange: (e) => { v.dhcp = e.target.checked; } })),
      h("td", { class: "c-mid" }, h("input", { type: "radio", name: "mgmt", checked: v.is_mgmt, "aria-label": `Gerência na ${nome()}`, onchange: () => { state.cfg.vlans.forEach((x) => (x.is_mgmt = x === v)); } })),
      h("td", { class: "c-fim" }, h("button", { class: "ghost", "aria-label": `Remover ${nome()}`, onclick: () => { state.cfg.vlans.splice(i, 1); rebuild(); redraw(); } }, "Remover")));
  });
  return h("section", { class: "stack-s" }, h("h2", {}, "VLANs"),
    h("div", { class: "scroll" }, h("table", { class: "edit t-vlans" }, thead("", "ID", "Nome", "Sub-rede", "Gateway", "Zona", "DHCP", "Gerência", ""), h("tbody", {}, rows))),
    h("div", { class: "actions" }, h("button", { onclick: () => { state.cfg.vlans.push({ id: "", name: "", subnet: "", gateway: "", dhcp: false, is_mgmt: false, zone: "" }); rebuild(); redraw(); } }, "Adicionar VLAN"),
      h("span", { class: "muted small" }, "Zona só é usada por Palo Alto e Sophos.")));
}

function portList(redraw, rebuild) {
  const vlanCell = (p) => {
    if (p.role === "trunk") return [h("span", { class: "cabos" }, trunkIds(p).map((id) => h("span", { class: `cabo ${vlanCor(id)}` }))),
      h("input", { class: "mono", value: p.trunk_vlans, "aria-label": `VLANs do tronco da porta ${p.number}`, placeholder: "10,20,30",
        oninput: (e) => { p.trunk_vlans = e.target.value; redraw(); }, onchange: () => { rebuild(); redraw(); } })];
    if (p.role !== "access") return h("span", { class: "muted" }, "—");
    const atual = String(p.access_vlan ?? "").trim(), ids = state.cfg.vlans.map((v) => String(v.id).trim()).filter(Boolean);
    const sel = h("select", { "aria-label": `VLAN de acesso da porta ${p.number}`, onchange: (e) => { p.access_vlan = e.target.value; rebuild(); redraw(); } },
      atual && ids.includes(atual) ? null : h("option", { value: atual, selected: true }, atual ? `${atual} (não existe)` : "escolha"),
      state.cfg.vlans.filter((v) => String(v.id).trim()).map((v) => h("option", { value: v.id, selected: String(v.id).trim() === atual }, `${v.id} ${v.name}`)));
    return [h("span", { class: `cabo ${vlanCor(atual)}` }), sel];
  };
  const rows = state.cfg.ports.map((p, i) => h("tr", {},
    h("td", {}, h("input", { class: "mono w-id", value: p.number, inputmode: "numeric", "aria-label": "Número da porta", oninput: (e) => { p.number = e.target.value; redraw(); } })),
    h("td", {}, h("select", { "aria-label": `Função da porta ${p.number}`, onchange: (e) => { p.role = e.target.value; rebuild(); redraw(); } },
      Object.entries(ROLES).map(([k, t]) => h("option", { value: k, selected: k === p.role }, t)))),
    h("td", {}, h("div", { class: "vlan-cell" }, vlanCell(p))),
    h("td", { class: "c-fim" }, h("button", { class: "ghost", "aria-label": `Remover porta ${p.number}`, onclick: () => { state.cfg.ports.splice(i, 1); rebuild(); redraw(); } }, "Remover"))));
  return h("section", { class: "stack-s" }, h("h2", {}, "Portas"),
    h("div", { class: "scroll" }, h("table", { class: "edit t-portas" }, thead("Porta", "Função", "VLAN", ""), h("tbody", {}, rows))),
    h("div", {}, h("button", { onclick: () => {
      const next = Math.max(0, ...state.cfg.ports.map((p) => Number(p.number) || 0)) + 1;
      state.cfg.ports.push({ number: next, role: "access", access_vlan: "", trunk_vlans: "" }); rebuild(); redraw();
    } }, "Adicionar porta")));
}

// Arrastar e soltar: a VLAN vem da tabela e cai numa porta. Acesso recebe a VLAN, tronco soma à lista,
// WAN e desativada recusam (mudar a função é decisão do formulário). Desfazer guarda até 20 passos, só em memória.
const undo = [];
let dndMsg = "", encaixe = null;  // encaixe: porta que acabou de receber um cabo pelo mouse (anima uma vez)
function dropVlan(p, vid) {
  if (!state.cfg.vlans.some((v) => String(v.id) === vid)) return `A VLAN ${vid} não existe nesta topologia.`;
  const before = { role: p.role, access_vlan: p.access_vlan, trunk_vlans: p.trunk_vlans };
  if (p.role === "access") {
    if (String(p.access_vlan) === vid) return `A porta ${p.number} já está na VLAN ${vid}.`;
    p.access_vlan = vid;
  } else if (p.role === "trunk") {
    const list = String(p.trunk_vlans).split(",").map((s) => s.trim()).filter(Boolean);
    if (list.includes(vid)) return `O tronco da porta ${p.number} já leva a VLAN ${vid}.`;
    p.trunk_vlans = [...list, vid].join(",");
  } else return `A porta ${p.number} é ${ROLES[p.role]}: mude a função dela no formulário antes de colocar uma VLAN.`;
  undo.push({ port: p, before });
  if (undo.length > 20) undo.shift();
  return p.role === "access" ? `Porta ${p.number} agora na VLAN ${vid}.` : `VLAN ${vid} somada ao tronco da porta ${p.number}.`;
}

// A frente do equipamento: um conector por porta e o cabo na cor da VLAN. Tronco leva um fio por VLAN; porta sem uso fica vazia.
function rack(changed) {
  const ports = [...state.cfg.ports].sort((a, b) => Number(a.number) - Number(b.number));
  const PER = 12, W = 1080, PAD = 24, TOP = 44, H = 150;
  const cols = Math.max(5, Math.min(ports.length, PER)), rows = Math.max(1, Math.ceil(ports.length / PER)), cw = (W - 2 * PAD) / cols;
  const curto = (t, n) => (t.length > n ? t.slice(0, n - 1) + "…" : t);
  const cabe = Math.max(6, Math.floor(cw / 8.2));
  const g = svg("svg", { viewBox: `0 0 ${W} ${TOP + rows * H}`, role: "img", "aria-label": `Frente do equipamento ${state.cfg.hostname}, ${plural(ports.length, "porta", "portas")}` });
  for (let r = 0; r < rows; r++) g.append(svg("rect", { class: "chassi", x: 1, y: r ? TOP + r * H - 14 : 1, width: W - 2, height: r ? 76 : 106, rx: 5 }));
  g.append(svg("text", { class: "f-host", x: PAD, y: 27 }, state.cfg.hostname || "sem hostname"));
  ports.forEach((p, i) => {
    const cx = PAD + (i % PER) * cw + cw / 2, y = TOP + Math.floor(i / PER) * H;
    const ids = p.role === "trunk" ? trunkIds(p) : [], vlan = state.cfg.vlans.find((v) => String(v.id).trim() === String(p.access_vlan).trim());
    const l1 = p.role === "access" ? `VLAN ${p.access_vlan || "?"}` : p.role === "trunk" ? "Tronco" : p.role === "wan" ? "WAN" : "sem uso";
    const l2 = p.role === "access" ? (vlan ? vlan.name : "") : p.role === "trunk" ? ids.join(", ") : p.role === "wan" ? "internet" : "";
    const fios = p.role === "access" ? [vlanCor(p.access_vlan)] : p.role === "wan" ? ["vwan"] : ids.slice(0, 6).map(vlanCor);
    const esp = p.role === "trunk" ? 5 : 11, x0 = cx - ((fios.length - 1) * esp) / 2;
    g.append(svg("g", {
      class: p === encaixe ? "drop encaixa" : "drop",
      ondragover: (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; e.currentTarget.classList.add("over"); },
      ondragleave: (e) => e.currentTarget.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); const n = undo.length; dndMsg = dropVlan(p, e.dataTransfer.getData("text/plain").trim()); encaixe = undo.length > n || undo.length === 20 ? p : null; changed(); encaixe = null; },
    }, svg("title", {}, `Porta ${p.number}, ${ROLES[p.role]}${l2 ? `: ${p.role === "access" ? l1 + " " : ""}${l2}` : ""}`),
      svg("rect", { class: "alvo", x: cx - cw / 2 + 3, y: y - 8, width: cw - 6, height: H - 12, rx: 4 }),
      svg("text", { class: "f-num", x: cx, y: y + 6 }, p.number),
      svg("path", { class: "rj45", d: `M${cx - 21} ${y + 13}h42v27h-8v5h-6v5h-14v-5h-6v-5h-8z` }),
      svg("path", { class: "pinos", d: [-12, -8, -4, 0, 4, 8, 12].map((k) => `M${cx + k} ${y + 15}v7`).join("") }),
      fios.length ? svg("path", { class: "bota", d: `M${cx - 15} ${y + 24}h30v17h-6v14a3 3 0 0 1-3 3h-12a3 3 0 0 1-3-3v-14h-6z` }) : null,
      fios.map((c, k) => svg("path", { class: `fio ${c}${p.role === "trunk" ? " fino" : ""}`, d: `M${x0 + k * esp} ${y + 58}V${y + 88}` })),
      svg("text", { class: "f-l1", x: cx, y: y + 108 }, l1),
      svg("text", { class: "f-l2", x: cx, y: y + 125 }, curto(l2, cabe))));
  });
  return g;
}

/* ---------- topologias salvas ---------- */
function savedPanel() {
  const msg = h("p", { class: "muted", "aria-live": "polite" }, state.flash);
  state.flash = "";
  const say = (text, error = false) => { msg.className = error ? "err" : "muted"; msg.textContent = text; };
  const hist = h("div", { class: "stack" });
  const sel = h("select", { id: "ts" }, h("option", { value: "" }, "Carregando..."));
  const nameIn = h("input", { id: "tn", maxlength: "63", value: state.topoName, placeholder: "ex.: matriz", oninput: (e) => { state.topoName = e.target.value.trim(); } });
  const path = (name) => `/topologies/${encodeURIComponent(name)}`;

  async function refresh() {
    try {
      const list = await api("/topologies");
      put(sel, h("option", { value: "" }, list.length ? "Escolha uma topologia" : "Nenhuma topologia salva"),
        list.map((t) => h("option", { value: t.name, selected: t.name === state.topoName }, `${t.name} · v${t.version} · ${t.updated_by}`)));
    } catch (e) { if (e.message !== "401") say(e.message, true); }
  }
  async function open(name, version) {
    try {
      const r = await api(version ? `${path(name)}/versions/${version}` : path(name));
      state.cfg = fromConfig(r.config); state.topoName = name;
      state.flash = version ? `Versão ${version} de ${name} carregada no formulário. Salve para torná-la a versão atual.` : `${name} aberta (versão ${r.version}).`;
      render();
    } catch (e) { if (e.message !== "401") say(e.message, true); }
  }
  async function history() {
    const name = state.topoName;
    if (!name) { say("Abra ou salve uma topologia primeiro.", true); return; }
    try {
      const vs = await api(`${path(name)}/versions`);
      const pick = (id, idx) => h("select", { id }, vs.map((v, i) => h("option", { value: v.version, selected: i === idx }, `v${v.version}`)));
      const from = pick("hf", Math.min(1, vs.length - 1)), to = pick("ht", 0);
      const diffOut = h("div", { "aria-live": "polite" });
      put(hist,
        h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Versão", "Quem", "Quando", ""].map((t) => h("th", {}, t)))),
          h("tbody", {}, vs.map((v) => h("tr", {}, h("td", { class: "mono" }, `v${v.version}`), h("td", { class: "mono" }, v.saved_by), h("td", {}, fmtTime(v.saved_at)),
            h("td", {}, h("button", { class: "ghost", onclick: () => open(name, v.version) }, "Abrir"))))))),
        vs.length > 1 ? h("div", { class: "row" }, h("label", { for: "hf" }, "De", from), h("label", { for: "ht" }, "Para", to),
          h("button", { onclick: async () => {
            try {
              const d = await api(`${path(name)}/diff?from=${from.value}&to=${to.value}`);
              put(diffOut, h("ul", { class: "issues" }, d.changes.length ? d.changes.map((c) => h("li", { class: "issue info" }, c)) : h("li", { class: "issue ok" }, "Nenhuma diferença.")));
            } catch (e) { if (e.message !== "401") put(diffOut, h("p", { class: "err" }, e.message)); }
          } }, "Comparar")) : h("p", { class: "muted" }, "Só existe uma versão."),
        diffOut);
    } catch (e) { if (e.message !== "401") say(e.message, true); }
  }

  let armed = false;  // excluir pede um segundo clique, sem caixa de diálogo
  const del = h("button", { class: "ghost", hidden: !can("admin"), onclick: async (e) => {
    const name = state.topoName;
    if (!name) { say("Abra uma topologia primeiro.", true); return; }
    if (!armed) { armed = true; e.target.textContent = `Confirmar exclusão de ${name}`; return; }
    try { await api(path(name), { method: "DELETE" }); state.topoName = ""; state.flash = `${name} excluída (a trilha de auditoria continua).`; render(); }
    catch (err) { if (err.message !== "401") say(err.message, true); }
  } }, "Excluir");
  const fileIn = h("input", { type: "file", accept: ".json,application/json", hidden: true, onchange: async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      if (f.size > 256 * 1024) throw new Error("Arquivo maior que 256 KB.");
      state.cfg = fromConfig(JSON.parse(await f.text()));
      state.flash = `Importado de ${f.name}. Confira, valide e salve.`; render();
    } catch (err) { say(err instanceof SyntaxError ? "O arquivo não é um JSON válido." : err.message, true); }
  } });

  // Importa o /export do RouterOS: o servidor devolve rascunho de topologia + recomendações (o texto não é guardado)
  const rscIn = h("input", { type: "file", accept: ".rsc,.txt,text/plain", hidden: true, onchange: async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      if (f.size > 256 * 1024) throw new Error("Arquivo maior que 256 KB.");
      const r = await api("/import/mikrotik", { method: "POST", body: { text: await f.text() } });
      state.cfg = fromConfig(r.config); state.topoName = "";
      state.importNotes = [...r.recommendations, ...r.ignored.map((m) => ({ level: "info", message: `Ignorado: ${m}` }))];
      state.flash = `Configuração de ${f.name} importada. Confira, marque a gerência, valide e salve.`; render();
    } catch (err) { if (err.message !== "401") say(err.message, true); }
  } });
  // Recomendações em lista densa: agrupadas por tipo (sem repetir o rótulo em cada linha), título curto e o resto como detalhe.
  const notes = h("div", { class: "stack-s recs-wrap" }, [["warning", "Recomendações"], ["info", "Avisos"]].map(([lvl, title]) => {
    const items = (state.importNotes || []).filter((n) => n.level === lvl);
    return items.length ? h("section", { class: `recs recs-${lvl}` }, h("h3", {}, `${title} (${items.length})`),
      h("ul", { class: "rowlist" }, items.map((n) => { const [t, d] = splitNote(n.message);
        return h("li", { class: `rec rec-${lvl}` }, h("span", { class: "rec-t" }, t), d ? h("span", { class: "rec-d" }, d) : null); }))) : null;
  }));

  refresh();
  return h("section", { class: "stack-s" },
    h("div", { class: "row salvas" },
      h("label", { for: "ts" }, "Topologia salva", sel),
      h("button", { onclick: () => { if (sel.value) open(sel.value); else say("Escolha uma topologia na lista.", true); } }, "Abrir"),
      h("label", { for: "tn" }, "Nome para salvar", nameIn),
      h("button", { disabled: !can("operator"), title: can("operator") ? null : "Salvar exige perfil operador ou admin", onclick: async () => {
        if (!state.topoName) { say("Dê um nome à topologia.", true); return; }
        try {
          const r = await api(path(state.topoName), { method: "PUT", body: payload() });
          say(r.changed ? `Salva: ${r.name} versão ${r.version}.` : "Nada mudou desde a última versão; nenhuma versão nova.");
          refresh(); if (hist.childElementCount) history();
        } catch (e) { if (e.message !== "401") say(e.status === 422 ? `Não salva. ${e.message}` : e.message, true); }
      } }, "Salvar versão"),
      h("button", { onclick: () => rscIn.click(), title: "Arquivo do /export do RouterOS v7" }, "Importar config MikroTik"), rscIn),
    h("div", { class: "actions sec" },
      h("button", { class: "ghost", onclick: history }, "Histórico"),
      h("button", { class: "ghost", onclick: () => download(`${state.cfg.hostname || "topologia"}.json`, JSON.stringify(payload(), null, 2), "application/json") }, "Exportar JSON"),
      h("button", { class: "ghost", onclick: () => fileIn.click() }, "Importar JSON"), fileIn, del),
    msg, notes, hist);
}

// Divide "Título: detalhe" em duas partes para a lista de recomendações; sem ":" curto, tudo vira título.
function splitNote(msg) {
  const i = msg.indexOf(": ");
  if (!(i > 0 && i <= 70)) return [msg, ""];
  const d = msg.slice(i + 2);
  return [msg.slice(0, i), d.charAt(0).toUpperCase() + d.slice(1)];
}

/* ---------- geração ---------- */
function gerarView(body) {
  const sel = h("select", { id: "vendor" }, state.vendors.map((v) => h("option", { value: v.id }, v.name)));
  const info = h("div", {});
  const notas = h("section", { class: "stack-s notas" });
  const out = h("div", { class: "stack-s", "aria-live": "polite" });
  const scoreBox = h("section", { class: "stack-s", "aria-live": "polite" });
  const loadScore = async () => {
    try { put(scoreBox, scoreView(await api(`/score?vendor=${encodeURIComponent(sel.value)}`, { method: "POST", body: payload() }))); }
    catch (e) { if (e.message !== "401") put(scoreBox, h("h2", {}, "Conferência de segurança"), h("ul", { class: "issues" }, e.message.split("\n").map((m) => h("li", { class: "issue error" }, m)))); }
  };
  const list = (title, items) => items && items.length ? h("details", {}, h("summary", {}, title), h("ul", {}, items.map((t) => h("li", {}, t)))) : null;
  const showInfo = () => {
    const v = state.vendors.find((x) => x.id === sel.value);
    put(info,
      h("p", {}, `${v.version}. ${v.output === "cli" ? "Linha de comando" : "XML para a API"}. `, h("span", { class: "muted" }, (v.lab || []).length ? "Testado em máquina virtual, ainda não em equipamento físico." : "Ainda não testado em equipamento físico."),
        (v.requires || []).length ? " Preencha a zona em cada VLAN." : null));
    put(notas, h("h2", {}, "Antes de aplicar"),
      list("Testes em laboratório", v.lab), list("O que o script supõe", v.assumptions), list("O que fica de fora", v.unsupported), list("Ainda sem confirmação na documentação", v.unverified),
      list("Documentação consultada", v.sources.map((s) => `${s.title} (${s.checked})`)));
    out.replaceChildren();
    loadScore();
  };
  sel.addEventListener("change", showInfo);
  const go = h("button", { class: "primary", disabled: !can("operator"), title: can("operator") ? null : "Gerar exige perfil operador ou admin", onclick: async () => {
    out.replaceChildren(h("p", { class: "muted" }, "Gerando..."));
    try {
      const text = await api(`/generate/${sel.value}`, { method: "POST", body: payload() });
      const v = state.vendors.find((x) => x.id === sel.value);
      const name = `${state.cfg.hostname}-${sel.value}.${v.output === "cli" ? "txt" : "xml"}`;
      out.replaceChildren(
        h("div", { class: "actions" },
          h("button", { onclick: async (e) => {
            const btn = e.currentTarget;
            try { await navigator.clipboard.writeText(text); btn.textContent = "Copiado"; }
            catch { btn.textContent = "Não foi possível copiar: selecione o texto abaixo"; }
          } }, "Copiar"),
          h("button", { onclick: () => download(name, text, "text/plain") }, "Baixar")),
        h("pre", { tabindex: "0", class: "script" }, text));
    } catch (e) { out.replaceChildren(h("ul", { class: "issues" }, e.message.split("\n").map((m) => h("li", { class: "issue error" }, m)))); }
  } }, "Gerar");
  // Relatório do auditor: todos os vendors num HTML para imprimir ou salvar em PDF. Funciona mesmo com topologia reprovada.
  const rep = h("button", { onclick: async (e) => {
    const btn = e.currentTarget; btn.disabled = true; btn.textContent = "Montando relatório...";
    try {
      download(`${state.cfg.hostname || "topologia"}-relatorio-auditor.html`, await api("/report", { method: "POST", body: payload() }), "text/html");
    } catch (err) { if (err.message !== "401") out.replaceChildren(h("ul", { class: "issues" }, err.message.split("\n").map((m) => h("li", { class: "issue error" }, m)))); }
    finally { btn.disabled = false; btn.textContent = "Baixar relatório do auditor"; }
  } }, "Baixar relatório do auditor");
  const vazio = () => h("p", { class: "vazio" }, "O script aparece aqui. Nada é enviado ao equipamento: você copia ou baixa.");
  sel.addEventListener("change", () => put(out, vazio()));
  body.append(h("h1", {}, `Configuração de ${state.cfg.hostname || "equipamento"}`),
    h("section", { class: "stack-s" }, h("div", { class: "row gerar" }, h("label", { for: "vendor" }, "Fabricante", sel), go, rep), info),
    h("div", { class: "cols cols-script" }, out, scoreBox), notas);
  // Compara o plano com o que já roda no equipamento. MikroTik: o servidor confronta o script inteiro com o /export.
  const findings = h("div", { class: "stack-s", "aria-live": "polite" });
  const fileLabel = h("span", {});
  const file = h("input", { type: "file", onchange: async () => {
    const f = file.files[0];
    if (!f) return;
    const vendor = sel.value;
    try {
      if (vendor === "mikrotik") {
        if (f.size > 200 * 1024) throw new Error("Escolha um arquivo de até 200 KB.");
        const r = await api("/compare/mikrotik", { method: "POST", body: { cfg: payload(), text: await f.text() } });
        if (sel.value === vendor) put(findings, compareView(r));
      } else {
        if (f.size > 1048576) throw new Error("Escolha um arquivo de até 1 MiB.");
        put(findings, inspectCisco(await f.text(), state.cfg).map((line) => h("p", {}, line)));
      }
    } catch (e) { if (e.message !== "401") put(findings, h("ul", { class: "issues" }, e.message.split("\n").map((m) => h("li", { class: "issue error" }, m)))); }
    finally { file.value = ""; }  // permite escolher o mesmo arquivo de novo depois de corrigir o plano
  } });
  const comparar = h("section", { class: "stack-s" });
  const showCompare = () => {
    findings.replaceChildren();
    const alvo = { mikrotik: ["Arquivo do /export (RouterOS v7)", ".rsc,.txt"], cisco: ["Saída completa do show running-config (Cisco IOS XE). Confere só o hostname e as interfaces de VLAN.", ".cfg,.conf,.txt"] }[sel.value];
    if (alvo) { fileLabel.textContent = alvo[0]; file.accept = alvo[1]; file.disabled = sel.value === "mikrotik" && !can("operator"); }
    put(comparar, h("h2", {}, "Comparar com o que está em uso"),
      alvo ? h("label", { class: "narrow" }, fileLabel, file) : h("p", { class: "muted" }, "Disponível para MikroTik e, de forma parcial, para Cisco."), findings);
  };
  sel.addEventListener("change", showCompare);
  body.append(comparar);
  if (state.vendors.length) { showInfo(); showCompare(); put(out, vazio()); }
}

const COMPARE_GROUPS = [["conflito", "Conflitos"], ["atencao", "Atenção"], ["altera", "Vai alterar"], ["cria", "Vai criar"],
  ["fica", "Continua no equipamento, fora do plano"], ["igual", "Já está como no plano"]];
function compareSummary(c) {
  if (c.conflito) return `Não aplique este script como está. ${c.conflito === 1 ? "1 item já existe ou não bate" : `${c.conflito} itens já existem ou não batem`} com o equipamento, e a importação para no primeiro erro, deixando a configuração pela metade.`;
  if (c.atencao) return "Nenhum conflito encontrado, mas confira os itens de atenção antes de aplicar.";
  return "Nenhum conflito encontrado entre o script e este export.";
}
function compareView(r) {
  return [h("p", { class: r.counts.conflito ? "issue error" : "" }, compareSummary(r.counts)),
    ...COMPARE_GROUPS.filter(([k]) => r.counts[k]).map(([k, title]) => h("details", { class: `recs recs-${k === "conflito" || k === "atencao" ? "warning" : "info"}`, open: k !== "igual" && k !== "fica" },
      h("summary", {}, `${title} (${r.counts[k]})`),
      h("ul", { class: "rowlist" }, r.items.filter((i) => i.status === k).map((i) => h("li", { class: "rec" }, h("span", { class: "rec-t" }, i.title), i.detail ? h("span", { class: "rec-d" }, i.detail) : null))))),
    h("p", { class: "muted small" }, "O script só cria e altera, nunca remove. A comparação usa o texto do export: ela não testa no equipamento nem sabe quantas portas ele tem. Faça backup antes de aplicar.")];
}

function inspectCisco(text, plan) {
  const lines = text.split(/\r?\n/);
  const hostname = lines.find((line) => /^hostname [\w.-]+\s*$/.test(line));
  if (!hostname) return ["Hostname não reconhecido. Confira o formato do arquivo."];
  const name = hostname.trim().split(/\s+/)[1];
  const svis = new Set(lines.map((line) => /^interface Vlan(\d+)\s*$/i.exec(line)?.[1]).filter(Boolean));
  const missing = plan.vlans.filter((v) => !svis.has(String(v.id)));
  return [name === plan.hostname ? "Hostname corresponde ao planejado." : `Hostname em uso: ${name}. Planejado: ${plan.hostname}.`,
    missing.length ? `Interfaces VLAN planejadas ausentes: ${missing.map((v) => v.id).join(", ")}.` : "Todas as interfaces VLAN planejadas estão presentes."];
}

// Primeiro o que falta corrigir, depois o que já está certo. A fonte de cada critério fica no relatório.
function scoreView(r) {
  const label = { ok: "Certo", falha: "Falta", nao_avaliado: "Não avaliado" };
  const ordem = { falha: 0, nao_avaliado: 1, ok: 2 };
  const frase = (t) => t.charAt(0).toUpperCase() + t.slice(1) + ".";
  return [
    h("h2", {}, "Conferência de segurança"),
    h("p", { class: "score" }, h("span", { class: "score-num" }, r.score ?? "—"), " de 100"),
    h("ul", { class: "chks" }, [...r.items].sort((a, b) => ordem[a.status] - ordem[b.status]).map((i) => h("li", { class: `chk chk-${i.status}` },
      h("span", { class: "chk-s" }, label[i.status]),
      h("span", { class: "chk-t" }, i.title, i.status === "ok" ? null : h("span", { class: "muted small" }, frase(i.reason))),
      h("span", { class: "chk-pts" }, i.weight)))),
    h("p", { class: "muted small" }, "Avalia a configuração planejada, não o equipamento. O que não dá para avaliar sai da conta."),
  ];
}

/* ---------- telemetria ---------- */
const STATUS_LABEL = { online: "no ar", attention: "atenção", offline: "fora do ar", no_ip: "sem IP", unchecked: "não verificado" };
const KINDS = ["roteador", "switch", "firewall", "access-point", "servidor", "outro"];

function countByStatus(devices) {
  const c = { online: 0, attention: 0, offline: 0, maintenance: 0 };
  for (const d of devices) { if (d.status in c) c[d.status]++; if (d.maintenance) c.maintenance++; }
  return c;
}
const filterDevices = (devices, site, floor) => devices.filter((d) => (!site || d.site === site) && (!floor || d.floor === floor));
function incidentAgeMinutes(since, now) {
  if (!since) return null;
  // SQLite devolve o datetime UTC sem offset. PostgreSQL inclui o offset.
  const time = Date.parse(/(?:Z|[+-]\d\d:\d\d)$/i.test(since) ? since : since + "Z");
  return Number.isFinite(time) ? Math.max(0, Math.floor((now - time) / 60000)) : null;
}

function activeIncidents(devices, now) {
  return devices.filter((d) => !d.maintenance && ["offline", "attention"].includes(d.status))
    .map((device) => ({ device, minutes: incidentAgeMinutes(device.status_since, now) }))
    .sort((a, b) => Number(b.device.status === "offline") - Number(a.device.status === "offline")
      || (b.minutes ?? -1) - (a.minutes ?? -1) || a.device.name.localeCompare(b.device.name));
}

function triage(devices) {
  const issues = devices.filter((d) => !d.maintenance && d.status !== "online");
  const guidance = {
    offline: "Duas rodadas sem resposta. Confira alimentação, enlace e serviço TCP.",
    attention: "Confira a perda, a latência e o detalhe da última transição.",
    no_ip: "Cadastre um endereço para iniciar as verificações.",
    unchecked: "Aguarda a primeira verificação deste endereço e porta.",
  };
  return issues.map((d) => `${d.name} · ${guidance[d.status] || d.status}`);
}
function sitesAndFloors(devices) {
  const uniq = (k) => [...new Set(devices.map((d) => d[k]).filter(Boolean))].sort();
  return { sites: uniq("site"), floors: uniq("floor") };
}

let telemetryTimer = null;

/* ---------- SOC: mapa 2D de fluxo das entradas (Canvas, sem biblioteca) ---------- */
// Origem agrupada por rede (/24 no IPv4, /64 no IPv6) -> firewall/WAN -> destino:porta. Sem GeoIP: não é mapa geográfico.
function srcNetwork(ip) {
  if (ip.includes(":")) {  // expande "::" antes de cortar os 4 primeiros grupos (2001:db8::1 -> 2001:db8:0:0::/64)
    const [head, tail = ""] = ip.split("::");
    const a = head ? head.split(":") : [], b = tail ? tail.split(":") : [];
    const groups = ip.includes("::") ? [...a, ...Array(8 - a.length - b.length).fill("0"), ...b] : ip.split(":");
    return groups.slice(0, 4).map((g) => g.replace(/^0+(?=.)/, "")).join(":") + "::/64";
  }
  return ip.split(".").slice(0, 3).join(".") + ".0/24";
}

function flowGraph(events, top = 6) {
  const tally = (key) => {
    const m = new Map();
    for (const e of events) {
      const k = key(e);
      const t = m.get(k) || { key: k, count: 0, pass: 0, block: 0 };
      t.count++; t[e.action === "pass" ? "pass" : "block"]++;
      m.set(k, t);
    }
    return [...m.values()].sort((a, b) => b.count - a.count || a.key.localeCompare(b.key));
  };
  const cut = (list) => list.length <= top ? list : [...list.slice(0, top - 1),
    list.slice(top - 1).reduce((o, t) => ({ key: "outras", count: o.count + t.count, pass: o.pass + t.pass, block: o.block + t.block }),
      { key: "outras", count: 0, pass: 0, block: 0 })];
  const srcKey = (e) => srcNetwork(e.src), fwKey = (e) => e.firewall + " / " + e.interface;
  const dstKey = (e) => e.dport == null ? e.dst : (e.dst.includes(":") ? "[" + e.dst + "]" : e.dst) + ":" + e.dport;
  const sources = cut(tally(srcKey)), fws = tally(fwKey), dsts = cut(tally(dstKey));
  const pick = (list, k) => list.some((t) => t.key === k) ? k : "outras";
  const links = new Map();
  for (const e of events) {
    const s = pick(sources, srcKey(e)), f = fwKey(e), d = pick(dsts, dstKey(e)), kind = e.action === "pass" ? "pass" : "block";
    for (const [a, b, side] of [[s, f, "in"], [f, d, "out"]]) {
      const id = side + "|" + a + "|" + b + "|" + kind;
      const l = links.get(id) || { side, a, b, kind, count: 0 };
      l.count++; links.set(id, l);
    }
  }
  return { sources, fws, dsts, links: [...links.values()].sort((x, y) => (x.kind === "pass") - (y.kind === "pass")) };
}

function demoSocEvents(now = Date.now()) {
  // Somente faixas de documentação (RFC 5737): nenhum IP real aparece na demonstração.
  const ext = ["198.51.100.23", "198.51.100.77", "203.0.113.5", "203.0.113.9", "192.0.2.44", "203.0.113.200"];
  const svc = [["10.0.0.10", 443], ["10.0.0.10", 22], ["10.0.0.20", 3389], ["10.0.0.30", 25]];
  return Array.from({ length: 60 }, (_, i) => {
    const [dst, dport] = svc[(i * 7) % svc.length];
    return { received: new Date(now - i * 20000).toISOString(), firewall: "192.0.2.1", interface: "igb0",
      action: dport === 443 && i % 3 === 0 ? "pass" : "block", src: ext[(i * 5) % ext.length], dst, sport: 40000 + i, dport, protocol: 6, tracker: "demo" };
  });
}

function socMap() {
  const canvas = h("canvas", { class: "socmap", role: "img", "aria-label": "Mapa de fluxo das entradas da WAN" });
  const caption = h("div", { class: "stack" });
  let graph = null, particles = [], raf = 0;
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  let palette = null;  // cores lidas uma vez por atualização, não a cada quadro
  const color = (name) => { palette ??= getComputedStyle(canvas); return palette.getPropertyValue(name).trim() || "#888"; };

  function layout(W, H) {
    const col = (list, x) => list.map((t, i) => ({ ...t, x, y: ((i + 1) * H) / (list.length + 1) }));
    const pos = { s: col(graph.sources, 210), f: col(graph.fws, W / 2), d: col(graph.dsts, W - 210) };
    const at = (list, k) => list.find((t) => t.key === k);
    // Permitido desenhado por último e 5 px abaixo, para não sumir sob o bloqueado do mesmo caminho.
    const shift = (p, l) => p && { x: p.x, y: p.y + (l.kind === "pass" ? 5 : 0) };
    return { pos, links: graph.links.map((l) => ({ ...l,
      p0: shift(l.side === "in" ? at(pos.s, l.a) : at(pos.f, l.a), l), p1: shift(l.side === "in" ? at(pos.f, l.b) : at(pos.d, l.b), l) }))
      .filter((l) => l.p0 && l.p1) };
  }

  function draw(t) {
    const ctx = canvas.getContext("2d"), dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth || 800, H = Math.max(220, 46 * Math.max(graph.sources.length, graph.dsts.length, graph.fws.length) + 40);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {  // realocar só quando o tamanho muda
      canvas.height = Math.round(H * dpr); canvas.width = Math.round(W * dpr); canvas.style.height = H + "px";
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const { pos, links } = layout(W, H);
    const col = { pass: color("--pass"), block: color("--err") }, ink = color("--ink"), muted = color("--muted"), line = color("--line");
    const curve = (a, b, u) => { const mx = (a.x + b.x) / 2; const k = 1 - u;
      return { x: k * k * k * a.x + 3 * k * k * u * mx + 3 * k * u * u * mx + u * u * u * b.x, y: k * k * k * a.y + 3 * k * k * u * a.y + 3 * k * u * u * b.y + u * u * u * b.y }; };
    const max = Math.max(1, ...links.map((l) => l.count));
    for (const l of links) {
      ctx.strokeStyle = col[l.kind]; ctx.globalAlpha = l.kind === "pass" ? .8 : .35; ctx.lineWidth = 1 + 5 * (l.count / max);
      ctx.beginPath(); ctx.moveTo(l.p0.x, l.p0.y);
      ctx.bezierCurveTo((l.p0.x + l.p1.x) / 2, l.p0.y, (l.p0.x + l.p1.x) / 2, l.p1.y, l.p1.x, l.p1.y); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    if (!reduce) {
      for (const p of particles) {
        const l = links[p.i];
        if (!l) continue;
        const u = (((t - p.t0) / p.dur) % 1 + 1) % 1, c = curve(l.p0, l.p1, u);
        ctx.fillStyle = col[l.kind]; ctx.beginPath(); ctx.arc(c.x, c.y, 3, 0, 2 * Math.PI); ctx.fill();
      }
    }
    ctx.font = "12px " + color("--mono"); ctx.textBaseline = "middle";
    const node = (list, align, dx) => list.forEach((n) => {
      ctx.fillStyle = n.block && !n.pass ? col.block : n.pass ? col.pass : line;
      ctx.beginPath(); ctx.arc(n.x, n.y, 6, 0, 2 * Math.PI); ctx.fill();
      ctx.fillStyle = ink; ctx.textAlign = align; ctx.fillText(n.key, n.x + dx, n.y - 8);
      ctx.fillStyle = muted; ctx.fillText(`${n.block} bloq · ${n.pass} perm`, n.x + dx, n.y + 8 + (dx ? 0 : 6));
    });
    node(pos.s, "right", -12); node(pos.f, "center", 0); node(pos.d, "left", 12);
    ctx.fillStyle = muted; ctx.textAlign = "center"; ctx.font = "600 12px " + color("--ui");
    [["Origem (rede)", 210], ["Firewall / WAN", W / 2], ["Destino interno", W - 210]].forEach(([txt, x]) => ctx.fillText(txt, x, 12));
  }

  function loop(t) {
    if (!canvas.isConnected) { cancelAnimationFrame(raf); raf = 0; return; }
    draw(t);
    if (!reduce) raf = requestAnimationFrame(loop);
  }

  function update(events, demo) {
    palette = null;  // relê as cores (o tema claro/escuro pode ter mudado)
    graph = flowGraph(events);
    if (!events.length) { canvas.hidden = true; put(caption, "Sem eventos para desenhar o mapa."); return; }
    canvas.hidden = false;
    const { links } = layout(800, 400);  // mesma ordem de links em qualquer tamanho: a partícula guarda só o índice
    particles = links.flatMap((l, i) => Array.from({ length: Math.min(6, l.count) }, (_, n) => ({ i, t0: -n * 400, dur: 2200 + (n % 3) * 400 })));
    put(caption, demo ? h("p", { class: "banner" }, "Dados de exemplo, com endereços de documentação (RFC 5737).") : null,
      h("p", { class: "muted" }, `${plural(events.length, "evento", "eventos")}. Traço mais grosso, mais eventos. Vermelho foi bloqueado; âmbar passou e merece revisão.`));
    if (!raf) raf = requestAnimationFrame(loop);
  }
  return { el: h("div", { class: "stack" }, h("div", { class: "scroll" }, canvas), caption), update };
}

function socView(body) {
  const ip = h("input", { placeholder: "IPv4 ou IPv6", maxlength: "45" });
  const action = h("select", {}, h("option", { value: "" }, "Todas"),
    h("option", { value: "pass" }, "Permitidas"), h("option", { value: "block" }, "Bloqueadas"));
  const sources = h("div", {});
  const groups = h("div", { class: "scroll" });
  const events = h("div", { class: "scroll" });
  const msg = h("p", { role: "status" });
  let query = "", version = 0, timer, demo = false;
  const map = socMap();
  const demoBtn = h("button", { onclick: () => { demo = !demo; demoBtn.textContent = demo ? "Sair do exemplo" : "Ver com dados de exemplo"; refresh(); } },
    "Ver com dados de exemplo");
  const form = h("form", { class: "row", onsubmit: (e) => {
    e.preventDefault();
    query = new URLSearchParams({ ip: ip.value.trim(), action: action.value }).toString();
    refresh();
  } }, h("label", {}, "IP de origem ou destino", ip), h("label", {}, "Decisão", action), h("button", {}, "Filtrar"));
  body.append(h("section", { class: "stack" }, h("div", { class: "row topo" }, h("h1", { class: "grow" }, "Firewall: entradas da WAN"), demoBtn),
    sources, h("section", {}, h("h2", {}, "De onde vem e para onde vai"), map.el), form, msg, groups, events));
  async function refresh() {
    clearTimeout(timer);
    if (!body.isConnected) return;
    const request = ++version;
    try {
      const data = await api("/soc/events?" + query);
      if (request !== version || !body.isConnected) return;
      map.update(demo ? demoSocEvents() : data.events, demo);
      put(sources, data.sources.length ? data.sources.map((s) => h("p", {},
        s.ip + " · " + s.wan + " · Último evento recebido: " + (s.last_event ? fmtTime(s.last_event) : "aguardando")))
        : h("p", { class: "muted" }, "Nenhum pfSense configurado para enviar eventos."));
      put(msg, data.events.length ? "Eventos mais recentes: " + data.events.length : "Nenhum evento para este filtro.");
      const header = ["Recebido", "Firewall / WAN", "Decisão", "Origem", "Destino", "Protocolo", "Regra (tracker)"];
      const endpoint = (addr, port) => port == null ? addr : (addr.includes(":") ? "[" + addr + "]" : addr) + ":" + port;
      const repeats = data.repeated_blocks || [];
      const labels = ["Ocorrências", "Primeiro / último recebimento", "Firewall / WAN", "Rede de origem", "Destino", "Protocolo"];
      put(groups, repeats.length ? h("section", {}, h("h3", {}, "Bloqueios repetidos nos eventos exibidos"),
        h("table", {}, h("thead", {}, h("tr", {}, labels.map((label) => h("th", {}, label)))),
          h("tbody", {}, repeats.map((g) => h("tr", {}, h("td", {}, g.count),
            h("td", {}, fmtTime(g.first) + " / " + fmtTime(g.last)), h("td", {}, g.firewall + " / " + g.interface),
            h("td", {}, g.network), h("td", {}, endpoint(g.dst, g.dport)),
            h("td", {}, ({6:"TCP",17:"UDP",1:"ICMP",58:"ICMPv6"})[g.protocol] || g.protocol)))))) : null);
      put(events, data.events.length ? h("table", {}, h("thead", {}, h("tr", {}, header.map((t) => h("th", {}, t)))),
        h("tbody", {}, data.events.map((e) => h("tr", {}, h("td", {}, fmtTime(e.received)),
          h("td", {}, e.firewall + " / " + e.interface),
          h("td", {}, h("span", { class: e.action === "pass" ? "badge warn" : "badge" }, e.action.toUpperCase())),
          h("td", {}, endpoint(e.src, e.sport)), h("td", {}, endpoint(e.dst, e.dport)),
          h("td", {}, ({6:"TCP",17:"UDP",1:"ICMP",58:"ICMPv6"})[e.protocol] || e.protocol), h("td", {}, e.tracker))))) : null);
    } catch (e) { if (request === version) put(msg, "Falha ao atualizar: " + e.message); }
    finally { if (body.isConnected && request === version) timer = setTimeout(refresh, 10000); }
  }
  refresh();
}

function observedServices(xml, ip) {
  if (/<!ENTITY\b/i.test(xml) || /<!DOCTYPE\b/i.test(xml.replace(/<!DOCTYPE\s+nmaprun\s*>/g, "")))
    throw new Error("Use um relatório Nmap XML sem definições externas.");
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.documentElement.tagName !== "nmaprun" || doc.querySelector("parsererror"))
    throw new Error("Arquivo inválido. Selecione um relatório XML do Nmap.");
  const hosts = [...doc.querySelectorAll("nmaprun > host")].filter((host) =>
    [...host.querySelectorAll(":scope > address")].some((addr) => addr.getAttribute("addrtype") === "ipv4" && addr.getAttribute("addr") === ip));
  if (!hosts.length) throw new Error("O IP deste equipamento não consta no relatório.");
  if (hosts.length > 1) throw new Error("O relatório contém registros duplicados deste IP. Selecione uma única coleta.");
  return [...hosts[0].querySelectorAll(":scope > ports > port")]
    .filter((port) => port.querySelector(":scope > state")?.getAttribute("state") === "open")
    .map((port) => ({ port: port.getAttribute("portid"), protocol: port.getAttribute("protocol"),
      service: port.querySelector(":scope > service")?.getAttribute("name") || "Não identificado" }));
}

function servicesPanel(ip) {
  const result = h("div", { "aria-live": "polite" });
  let request = 0;
  const input = h("input", { type: "file", accept: ".xml", disabled: !ip, onchange: async () => {
    const version = ++request, file = input.files[0];
    put(result);
    if (!file) return;
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error("Selecione um arquivo de até 2 MiB.");
      const rows = observedServices(await file.text(), ip);
      if (version !== request) return;
      put(result, rows.length ? h("table", {},
        h("thead", {}, h("tr", {}, ["Porta", "Protocolo", "Serviço no relatório"].map((s) => h("th", {}, s)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, r.port), h("td", {}, r.protocol), h("td", {}, r.service)))))
        : h("p", {}, "Nenhuma porta individual com estado aberto foi listada para este IP."),
        h("p", {}, "Serviços previstos na topologia: não informados."));
    } catch (e) { if (version === request) put(result, e.message); }
  } });
  return h("section", { class: "stack-s" }, h("h3", {}, "Serviços observados"), h("label", {}, "Importar relatório Nmap XML", input),
    h("p", { class: "muted" }, ip ? "Leitura local das portas registradas para " + ip + "." : "Cadastre um IP para associar o relatório."), result);
}

function portMbps(before, after, seconds) {
  if (!(seconds > 0) || !/^\d+$/.test(before) || !/^\d+$/.test(after)) return null;
  const delta = BigInt(after) - BigInt(before);
  return delta < 0n ? null : Number(delta) * 8 / seconds / 1000000;
}

function portMonitor() {
  const panel = h("div", { "aria-live": "polite" });
  let previous = null;
  const history = [];
  const label = (status) => ({1:"Ativa", 2:"Inativa", 3:"Em teste", 4:"Desconhecida", 5:"Dormente", 6:"Ausente", 7:"Camada inferior inativa"})[status] || "Sem leitura";
  function update(sample, time) {
    const prior = new Map((previous?.ports || []).map((p) => [p.index, p]));
    const seconds = previous?.uptime_seconds != null && sample.uptime_seconds != null
      ? sample.uptime_seconds - previous.uptime_seconds : 0;
    const format = (n) => n == null ? "—" : n.toLocaleString("pt-BR", {maximumFractionDigits:3});
    const rows = sample.ports.map((p) => {
      const old = seconds > 0 ? prior.get(p.index) : null;
      if (old?.oper_status != null && p.oper_status != null && old.oper_status !== p.oper_status) {
        history.unshift(time.toLocaleTimeString("pt-BR") + " · Porta " + p.index + " · " + label(old.oper_status) + " → " + label(p.oper_status));
      }
      return h("tr", {}, h("td", {}, p.index), h("td", {}, label(p.oper_status)),
        h("td", {}, format(portMbps(old?.rx_octets, p.rx_octets, seconds))),
        h("td", {}, format(portMbps(old?.tx_octets, p.tx_octets, seconds))),
        h("td", {}, p.rx_octets ?? "—"), h("td", {}, p.tx_octets ?? "—"));
    });
    history.splice(20);
    put(panel, h("p", {}, "Leitura às " + time.toLocaleTimeString("pt-BR") + " · CPU: " +
      (sample.cpu_percent ?? "—") + "% · Uptime do agente: " + (sample.uptime_seconds ?? "—") + " s"),
      h("div", {class:"scroll"}, h("table", {}, h("thead", {}, h("tr", {},
        ["Porta (ifIndex)", "Estado", "RX (Mbps)", "TX (Mbps)", "RX (octetos)", "TX (octetos)"].map((v) => h("th", {}, v)))),
        h("tbody", {}, rows))),
      h("p", {class:"muted"}, "As taxas exigem duas leituras válidas. O horário da mudança indica quando ela foi observada."),
      h("h3", {}, "Mudanças observadas nesta sessão"),
      history.length ? h("ul", {}, history.map((line) => h("li", {}, line))) : h("p", {}, "Nenhuma mudança observada."));
    previous = sample;
  }
  return { panel, update };
}

function portsDemo() {
  const monitor = portMonitor();
  const start = Date.now();
  let step = 0;
  const button = h("button", {class:"primary", onclick: () => { step = (step + 1) % 3; if (!step) portsDemo(); else draw(); }});
  function draw() {
    const down = step === 1;
    monitor.update({cpu_percent:[12,15,11][step], uptime_seconds:86400 + step * 10,
      ports:[{index:1, oper_status:1, rx_octets:String(50000000 + step * 12500000), tx_octets:String(20000000 + step * 2500000)},
             {index:2, oper_status:down ? 2 : 1, rx_octets:step === 2 ? "6250000" : "5000000", tx_octets:"3000000"}]},
      new Date(start + step * 10000));
    button.textContent = ["Simular queda na porta 2", "Simular recuperação", "Reiniciar demonstração"][step];
  }
  put(root, h("main", {class:"stack"}, h("section", {class:"stack-s"}, h("h1", {}, "Painel de portas"),
    h("p", {class:"banner"}, "Dados fictícios de um switch de filial."),
    h("p", {}, "Avance as leituras para acompanhar o tráfego e identificar a porta que perdeu o enlace."), button, monitor.panel)));
  draw();
}

function telemetriaView(body) {
  const holder = h("div", { class: "stack" });
  const detail = h("div", { class: "stack" });
  const chart = h("div", { class: "chart", hidden: true });
  const filt = { site: "", floor: "" };
  let devices = [], selected = null, picked = null;
  let noc = false, snmpPanel = null;
  clearInterval(telemetryTimer);  // a lista se atualiza sozinha só enquanto esta aba está aberta
  telemetryTimer = setInterval(() => {
    if (state.tab !== "telemetria" || !document.contains(holder)) { clearInterval(telemetryTimer); return; }
    if (noc) {
      const groups = [...new Set(devices.map((d) => JSON.stringify([d.site, d.floor])))].sort();
      if (groups.length) {
        const i = groups.indexOf(JSON.stringify([filt.site, filt.floor]));
        [filt.site, filt.floor] = JSON.parse(groups[(i + 1) % groups.length]);
      }
    }
    load();
  }, 30000);

  const statusBadge = (s) => h("span", { class: `st st-${s}` }, STATUS_LABEL[s] || s);

  function deviceForm(d) {
    const isNew = !d;
    d = d || { name: "", vendor: null, ip: "", kind: "outro", model: "", site: "", floor: "", check_port: 22, maintenance: false };
    const f = {
      name: h("input", { maxlength: "63", value: d.name, placeholder: "CHR-LAB" }),
      vendor: h("select", {}, h("option", { value: "" }, "não informado"), state.vendors.map((v) => h("option", { value: v.id }, v.name))),
      ip: h("input", { value: d.ip || "", placeholder: "192.168.10.1", inputmode: "decimal" }),
      kind: h("select", {}, KINDS.map((k) => h("option", { value: k }, k))),
      model: h("input", { maxlength: "64", value: d.model, placeholder: "CHR 7.23" }),
      site: h("input", { maxlength: "64", value: d.site, placeholder: "Matriz" }),
      floor: h("input", { maxlength: "16", value: d.floor, placeholder: "2" }),
      check_port: h("input", { type: "number", min: "1", max: "65535", value: d.check_port }),
      maintenance: h("input", { type: "checkbox", checked: d.maintenance }),
    };
    f.vendor.value = d.vendor || ""; f.kind.value = d.kind;
    const msg = h("p", { class: "err", role: "alert" });
    const data = () => ({ vendor: f.vendor.value || null, ip: f.ip.value.trim() || null, kind: f.kind.value, model: f.model.value.trim(),
      site: f.site.value.trim(), floor: f.floor.value.trim(), check_port: toInt(f.check_port.value) || 22, maintenance: f.maintenance.checked });
    const noOp = can("operator") ? null : "Exige perfil operador ou admin";
    return h("div", { class: "stack" },
      h("div", { class: "grid3" },
        isNew ? h("label", {}, "Nome", f.name) : null,
        h("label", {}, "IP", f.ip), h("label", {}, "Porta verificada", f.check_port),
        h("label", {}, "Tipo", f.kind), h("label", {}, "Fabricante", f.vendor), h("label", {}, "Modelo", f.model),
        h("label", {}, "Sede", f.site), h("label", {}, "Piso", f.floor)),
      h("label", { class: "check" }, f.maintenance, "Em manutenção (quedas ficam registradas como esperadas)"),
      msg,
      h("div", { class: "actions" },
        h("button", { class: "primary", disabled: !can("operator"), title: noOp, onclick: async () => {
          msg.textContent = "";
          try {
            if (isNew) await api("/devices", { method: "POST", body: { name: f.name.value.trim(), ...data() } });
            else await api(`/devices/${encodeURIComponent(d.name)}`, { method: "PATCH", body: data() });
            if (isNew) selected = f.name.value.trim();
            load();
          } catch (e) { msg.textContent = e.message; }
        } }, isNew ? "Cadastrar" : "Salvar"),
        !isNew && can("admin") ? h("button", { onclick: async () => {
          try { await api(`/devices/${encodeURIComponent(d.name)}`, { method: "DELETE" }); selected = null; load(); }
          catch (e) { msg.textContent = e.message; }
        } }, "Excluir") : null));
  }

  async function showDetail() {
    const d = devices.find((x) => x.name === selected);
    if (!d) { put(detail); chart.hidden = true; return; }
    const events = await api(`/devices/${encodeURIComponent(d.name)}/events?limit=20`);
    if (selected !== d.name) return;
    if (!snmpPanel || snmpPanel.name !== d.name || snmpPanel.ip !== d.ip) {
      const result = h("div", { "aria-live": "polite" });
      const ports = portMonitor();
      const read = h("button", { disabled: !can("operator") || !d.ip, onclick: async () => {
        read.disabled = true;
        try {
          const s = await api(`/devices/${encodeURIComponent(d.name)}/snmp`, { method: "POST" });
          put(result);
          ports.update(s, new Date());
        } catch (e) { put(result, e.message); } finally { read.disabled = false; }
      } }, "Consultar portas por SNMPv3");
      snmpPanel = { name: d.name, ip: d.ip, el: h("div", { class: "stack-s" }, h("div", {}, read), result, ports.panel, servicesPanel(d.ip)) };
    }
    put(detail, h("section", { class: "stack-s" }, h("h2", { class: "mono" }, d.name), deviceForm(d), snmpPanel.el,
      h("h3", {}, "Histórico de falhas"),
      events.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Quando", "De", "Para", "Detalhe"].map((t) => h("th", {}, t)))),
        h("tbody", {}, events.map((e) => h("tr", {}, h("td", {}, fmtWhen(e.ts)), h("td", {}, statusBadge(e.from_status)),
          h("td", {}, statusBadge(e.to_status), e.maintenance ? h("span", { class: "badge warn" }, "manutenção") : null), h("td", {}, e.detail)))))
        : h("p", { class: "muted" }, "Nenhuma mudança de estado registrada ainda."),
      chart));
    picked = { device: d.name, metric: "latency_ms" };
    draw();
  }

  async function load() {
    try {
      const [list, latest] = await Promise.all([api("/devices"), api("/telemetry/latest")]);
      devices = list;
      const sim = latest.some((m) => m.source === "simulated");
      const sf = sitesAndFloors(devices);
      const shown = noc ? devices.filter((d) => d.site === filt.site && d.floor === filt.floor) : filterDevices(devices, filt.site, filt.floor);
      const c = countByStatus(shown);
      const incidents = activeIncidents(shown, Date.now());
      const pick = (k, opts, label) => {
        const s = h("select", { onchange: (e) => { filt[k] = e.target.value; load(); } }, h("option", { value: "" }, "todos"), opts.map((o) => h("option", { value: o }, o)));
        s.value = filt[k];
        return h("label", {}, label, s);
      };
      const noOp = can("operator") ? null : "Exige perfil operador ou admin";
      const dica = new Map(shown.map((d) => [d.name, triage([d])[0]?.split(" · ").slice(1).join(" · ") || ""]));
      const verificar = shown.filter((d) => !d.maintenance && ["no_ip", "unchecked"].includes(d.status)).length;
      const ha = (m) => m == null ? "início desconhecido" : m === 0 ? "menos de 1 min" : fmtDuration(m * 60);
      put(holder,
        h("div", { class: "row topo" }, h("h1", { class: "grow" }, "Equipamentos"),
          noc ? h("strong", {}, `${filt.site || "Sem sede"} · ${filt.floor || "Sem piso"}`) : pick("site", sf.sites, "Sede"),
          noc ? null : pick("floor", sf.floors, "Piso"),
          h("button", { title: "Alterna entre as sedes e pisos a cada 30 s", onclick: () => {
            noc = !noc; selected = null;
            filt.site = noc && devices.length ? devices[0].site : "";
            filt.floor = noc && devices.length ? devices[0].floor : "";
            load();
          } }, noc ? "Sair do modo NOC" : "Modo NOC"),
          h("button", { class: "primary", disabled: !can("operator") || !devices.length, title: noOp, onclick: async () => {
            try { await api("/monitor/run", { method: "POST" }); load(); } catch (e) { alert(e.message); }
          } }, "Verificar agora")),
        shown.length ? h("p", { class: "contagem" }, [
          c.offline ? h("b", { class: "bad" }, `${c.offline} fora do ar`) : null, c.attention ? h("b", { class: "fair" }, `${c.attention} em atenção`) : null,
          h("span", {}, `${c.online} no ar`), c.maintenance ? h("span", {}, `${c.maintenance} em manutenção`) : null, verificar ? h("span", {}, `${verificar} sem verificação`) : null]) : null,
        incidents.length ? h("section", { class: "stack-s" }, h("h2", {}, "Verificar primeiro"),
          h("ol", { class: "fila" }, incidents.slice(0, 5).map(({ device: d, minutes }) => h("li", {},
            h("button", { class: "link mono", onclick: async () => {
              selected = d.name;
              await load();
              if (selected === d.name) detail.scrollIntoView({ block: "start" });
            } }, d.name), statusBadge(d.status),
            h("span", {}, `${d.site || "Sem sede"}, piso ${d.floor || "não informado"}`), h("span", {}, ha(minutes)), h("span", { class: "muted" }, dica.get(d.name))))),
          incidents.length > 5 ? h("p", { class: "muted small" }, `Mais ${incidents.length - 5} na tabela abaixo.`) : null) : null,
        shown.length ? h("div", { class: "scroll" }, h("table", {}, thead("Nome", "Estado", "Tipo", "Modelo", "Sede", "Piso", "Endereço", ["Latência", "num"], "Desde"),
          h("tbody", {}, shown.map((d) => h("tr", { class: "pick", tabindex: "0", "aria-selected": String(d.name === selected),
            onclick: () => { selected = d.name; load(); }, onkeydown: (e) => { if (e.key === "Enter") { selected = d.name; load(); } } },
            h("td", { class: "mono" }, d.name), h("td", {}, statusBadge(d.status), d.maintenance ? h("span", { class: "muted" }, "em manutenção") : null),
            h("td", {}, d.kind), h("td", {}, d.model), h("td", {}, d.site), h("td", {}, d.floor),
            h("td", { class: "mono" }, d.ip ? `${d.ip}:${d.check_port}` : "—"),
            h("td", { class: "num" }, d.latency_ms == null ? "—" : `${fmtNum(d.latency_ms, 1)} ms`),
            h("td", {}, d.status_since ? fmtWhen(d.status_since) : "—"))))))
          : h("p", { class: "muted" }, devices.length ? "Nenhum equipamento neste filtro." : "Nenhum equipamento. Cadastre o primeiro abaixo."),
        h("p", { class: "muted small" }, "A verificação abre uma conexão TCP na porta do endereço. Sem porta aberta para este servidor, o equipamento aparece fora do ar."),
        detail,
        can("operator") && !noc ? h("details", { open: !devices.length }, h("summary", {}, "Adicionar equipamento"), deviceForm(null)) : null,
        sim ? h("section", { class: "stack-s" }, h("h2", {}, "Leituras simuladas"),
          h("p", { class: "banner" }, "Números simulados (TELEMETRY_SOURCE=simulated). Não são medições."),
          h("div", { class: "actions" }, h("button", { disabled: !can("operator"), title: noOp, onclick: async () => {
            try { await api("/telemetry/collect", { method: "POST" }); load(); } catch (e) { alert(e.message); }
          } }, "Coletar agora"))) : null);
      await showDetail();
    } catch (e) { if (e.message !== "401") put(holder, h("p", { class: "issue error" }, e.message)); }
  }

  async function draw() {
    const rows = (await api(`/telemetry/${encodeURIComponent(picked.device)}?metric=${encodeURIComponent(picked.metric)}&limit=60`)).reverse();
    if (!rows.length) { chart.hidden = true; return; }
    const vals = rows.map((r) => r.value), lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const X0 = 56, X1 = 712, Y0 = 14, Y1 = 104;  // área útil do gráfico dentro do viewBox 720 x 120
    const pts = vals.map((v, i) => `${vals.length === 1 ? (X0 + X1) / 2 : X0 + (i / (vals.length - 1)) * (X1 - X0)},${Y1 - ((v - lo) / span) * (Y1 - Y0)}`).join(" ");
    chart.hidden = false;
    chart.replaceChildren(h("h3", {}, "Latência (ms)"),
      svg("svg", { viewBox: "0 0 720 120", role: "img", "aria-label": `Histórico de latência em ${picked.device}` },
        svg("polyline", { class: "line", points: pts }),
        svg("text", { class: "axis", x: 0, y: Y0 + 4 }, fmtNum(hi, 1)), hi === lo ? null : svg("text", { class: "axis", x: 0, y: Y1 + 4 }, fmtNum(lo, 1))),
      h("p", { class: "muted" }, `${plural(rows.length, "verificação", "verificações")}, da mais antiga para a mais nova.`));
  }
  body.append(holder); load();
}

/* ---------- painel (visão geral para NOC/TV) ---------- */
// Lógica pura primeiro (testada em tests/js/ui_logic.js), depois a tela.
function timelineRects(segments, start, end, width) {
  const t0 = Date.parse(start), span = Date.parse(end) - t0;
  if (!(span > 0)) return [];
  return segments.map((s) => {
    const a = Math.max(0, Date.parse(s.start) - t0), b = Math.min(span, Date.parse(s.end) - t0);
    return { status: s.status, maintenance: !!s.maintenance, x: (a / span) * width, w: Math.max(0, ((b - a) / span) * width), start: s.start, end: s.end };
  }).filter((r) => r.w > 0);
}

// Mapa 3D do Painel: cada sede vira um prédio, cada piso uma laje (térreo embaixo) e cada equipamento um bloco
// no piso dele, em grade. Só calcula posições; quem desenha é painel3d.js.
const ordemPiso = (f) => (/^t(érreo)?$/i.test(f) ? 0 : /^\d+$/.test(f) ? Number(f) : 999);
function montarMapa3d(devices, passo = 1.2, vao = 2.4, altura = 1.4) {
  const sedes = [], blocos = [];
  let x0 = 0;
  for (const [site, floors] of groupBySiteFloor(devices)) {
    const pisos = [...floors].sort((a, b) => ordemPiso(a[0]) - ordemPiso(b[0]) || String(a[0]).localeCompare(String(b[0])));
    const lado = Math.max(2, ...pisos.map(([, l]) => Math.ceil(Math.sqrt(l.length))));
    const largura = lado * passo + 0.6, cx = x0 + largura / 2;
    sedes.push({ nome: site, x: cx, largura, pisos: pisos.map(([f], k) => ({ nome: f === "Sem piso" ? f : "Piso " + f, y: k * altura })) });
    pisos.forEach(([, list], k) => list.forEach((d, i) => blocos.push({
      name: d.name, kind: d.kind || "outro", status: d.status, maintenance: !!d.maintenance, availability: d.availability ?? null,
      x: cx + ((i % lado) - (lado - 1) / 2) * passo, y: k * altura, z: (Math.floor(i / lado) - (lado - 1) / 2) * passo })));
    x0 += largura + vao;
  }
  const largura = Math.max(0, x0 - vao);
  sedes.forEach((s) => { s.x -= largura / 2; }); blocos.forEach((b) => { b.x -= largura / 2; });
  return { sedes, blocos, largura, altura: Math.max(1, ...sedes.map((s) => s.pisos.length)) * altura };
}

function fleetSummary(devices) {
  const measured = devices.filter((d) => d.availability != null);
  return {
    total: devices.length,
    avg: measured.length ? Math.round(100 * measured.reduce((n, d) => n + d.availability, 0) / measured.length) / 100 : null,
    down: devices.filter((d) => d.status === "offline" && !d.maintenance).length,
    downtime: devices.reduce((n, d) => n + (d.downtime_seconds || 0), 0),
  };
}

function groupBySiteFloor(devices) {
  const sites = new Map();
  for (const d of devices) {
    const site = d.site || "Sem sede", floor = d.floor || "Sem piso";
    if (!sites.has(site)) sites.set(site, new Map());
    const floors = sites.get(site);
    if (!floors.has(floor)) floors.set(floor, []);
    floors.get(floor).push(d);
  }
  return [...sites].map(([site, floors]) => [site, [...floors]]);
}

function fmtDuration(seconds) {
  if (!seconds) return "0 min";
  const d = Math.floor(seconds / 86400), hh = Math.floor((seconds % 86400) / 3600), m = Math.floor((seconds % 3600) / 60);
  return [d ? d + " d" : "", hh ? hh + " h" : "", !d && m ? m + " min" : ""].filter(Boolean).join(" ") || "menos de 1 min";
}

let painelTimer = null;

// O estado nunca depende só da cor: quem foge do normal leva também um sinal. No ar fica sem sinal, para não competir.
const SINAL = { offline: "M4.8 4.8l6.4 6.4M11.2 4.8l-6.4 6.4M8 1.2a6.8 6.8 0 1 0 0 13.6A6.8 6.8 0 0 0 8 1.2", attention: "M8 1.8 15 14H1zM8 6.2v3.6M8 12v.01", maint: "M5.5 5v6M10.5 5v6" };
const sinal = (st) => SINAL[st] ? svg("svg", { class: "ico", viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("path", { d: SINAL[st] })) : null;

function painelView(body) {
  const holder = h("div", { class: "stack" });
  let hours = 24;
  const period = h("select", { "aria-label": "Período", onchange: (e) => { hours = Number(e.target.value); load(); } },
    [[1, "Última hora"], [24, "Últimas 24 horas"], [168, "Últimos 7 dias"]].map(([v, t]) => h("option", { value: v, selected: v === hours }, t)));
  const screen = h("section", { class: "stack painel" });
  const full = h("button", { onclick: () => document.fullscreenElement ? document.exitFullscreen() : screen.requestFullscreen?.() }, "Tela cheia");
  // Mapa 3D (sob demanda): o contêiner vive fora de load() para o canvas sobreviver às atualizações de 30 s.
  const mapaBox = h("div", { class: "mapa3d-box" });
  let mapa = null, ultimos = [];
  const linha = (name) => screen.querySelector(`.dev[data-name="${CSS.escape(name)}"]`);
  const marcar = (name) => { screen.querySelectorAll(".dev-hl").forEach((e) => e.classList.remove("dev-hl")); if (name) linha(name)?.classList.add("dev-hl"); };
  const btnMapa = h("button", { class: "ghost", "aria-pressed": "false", onclick: async () => {
    if (mapa) { mapa.destroy(); mapa = aberto3d = null; mapaBox.replaceChildren(); btnMapa.textContent = "Mapa 3D"; btnMapa.setAttribute("aria-pressed", "false"); return; }
    btnMapa.disabled = true;
    try {
      const m = await import("/static/painel3d.js");
      if (!document.contains(holder)) return;  // saiu do Painel durante o carregamento: não cria WebGL solto
      mapa = aberto3d = m.abrir(mapaBox, montarMapa3d(ultimos), corCss, {
        aoPassar: (name) => marcar(name),
        aoEscolher: (name) => { const l = linha(name); if (l) { marcar(name); l.scrollIntoView({ block: "nearest", behavior: "smooth" }); l.focus({ preventScroll: true }); } },
      });
      if (mapa) { btnMapa.textContent = "Fechar mapa 3D"; btnMapa.setAttribute("aria-pressed", "true"); }
      else mapaBox.replaceChildren(h("p", { class: "muted" }, "Este navegador não tem suporte a 3D (WebGL). A lista abaixo mostra o mesmo."));
    } catch (e) { mapaBox.replaceChildren(h("p", { class: "issue error" }, "Não foi possível abrir o mapa 3D: " + e.message)); }
    finally { btnMapa.disabled = false; }
  } }, "Mapa 3D");
  clearInterval(painelTimer);
  painelTimer = setInterval(() => {
    if (state.tab !== "painel" || !document.contains(holder)) { clearInterval(painelTimer); return; }
    load();
  }, 30000);

  const avail = (v) => v == null ? "—" : fmtNum(v) + "%";

  async function load() {
    try {
      const data = await api(`/monitor/overview?hours=${hours}`);
      if (!document.contains(holder)) return;  // resposta tardia: o Painel (e o mapa) já foram desmontados
      const sum = fleetSummary(data.devices);
      const W = 720, ROW = 24;
      const TL_LABEL = { ...STATUS_LABEL, maint: "em manutenção" };
      // A linha fina é o normal; só o que fugiu dele ganha altura e cor. Queda curta continua visível (mínimo de 3 unidades).
      const ALT = { online: 4, offline: 22, attention: 12, maint: 8, unchecked: 0, no_ip: 0 };
      const timeline = (d) => svg("svg", { viewBox: `0 0 ${W} ${ROW}`, preserveAspectRatio: "none", class: "tl", role: "img",
        "aria-label": `Histórico de ${d.name} no período: disponibilidade ${avail(d.availability)}` },
        timelineRects(d.segments, data.start, data.end, W).map((r) => ({ ...r, st: r.maintenance ? "maint" : r.status }))
          .sort((a, b) => (ALT[a.st] ?? 0) - (ALT[b.st] ?? 0)).filter((r) => ALT[r.st])
          .map((r) => svg("rect", { class: `tl-${r.st}`, x: Math.min(r.x, W - 3), y: (ROW - ALT[r.st]) / 2, width: r.st === "online" ? r.w : Math.max(3, r.w), height: ALT[r.st] },
            svg("title", {}, `${fmtWhen(r.start)} até ${fmtWhen(r.end)}: ${TL_LABEL[r.st]}`))));
      // Só quem caiu desde a última atualização chama atenção, uma vez
      const antes = new Map(ultimos.map((d) => [d.name, d.status]));
      const caiu = (d) => d.status === "offline" && !d.maintenance && antes.has(d.name) && antes.get(d.name) !== "offline";
      const row = (d) => h("li", { class: `dev dev-${d.status}${d.maintenance ? " dev-maint" : ""}${caiu(d) ? " caiu" : ""}`, "data-name": d.name, tabindex: "-1",
          onmouseenter: () => mapa?.destacar(d.name), onmouseleave: () => mapa?.destacar(null) },
        h("span", { class: "dev-id" }, h("span", { class: "mono dev-name", title: d.name }, d.name),
          h("span", { class: "dev-meta" }, [d.kind || "equipamento", d.floor ? "piso " + d.floor : null].filter(Boolean).join(", "))),
        h("span", { class: "dev-tipo" }, d.kind || "equipamento"), h("span", { class: "dev-piso" }, d.floor || "—"),
        timeline(d),
        h("span", { class: "dev-av" }, avail(d.availability)),
        h("span", { class: `st st-${d.maintenance ? "maint" : d.status}` }, sinal(d.maintenance ? "maint" : d.status), d.maintenance ? "em manutenção" : STATUS_LABEL[d.status] || d.status));
      const alerta = sum.down > 0;
      const fora = data.devices.filter((d) => d.status === "offline" && !d.maintenance);
      // "há quanto tempo" vem do último trecho medido: o estado atual só vale desde o início dele.
      const desde = (d) => { const u = d.segments[d.segments.length - 1]; return u && u.status === "offline" ? Math.round((Date.parse(data.end) - Date.parse(u.start)) / 1000) : null; };
      const problemas = data.devices.length !== fora.length && data.devices.some((d) => d.status === "attention" && !d.maintenance);
      // A tela é refeita a cada carga; quem estava com o foco (o seletor de período, Tela cheia) volta a tê-lo.
      const foco = screen.contains(document.activeElement) ? document.activeElement : null;
      put(screen,
        h("div", { class: "row topo" }, h("h1", { class: "grow" }, "Painel"), period, full),
        // Uma frase diz o que está acontecendo, com nome e tempo. Cor só quando há algo fora do ar.
        h("div", { class: `resumo${alerta ? " alerta" : ""}`, role: "status" },
          h("p", { class: "resumo-frase" }, !sum.total ? "Nenhum equipamento cadastrado."
            : alerta ? [sinal("offline"), h("span", { class: "resumo-fora" }, String(sum.down)), " fora do ar: ", fora.slice(0, 3).map((d) => d.name + (desde(d) ? `, há ${fmtDuration(desde(d)).replaceAll(" ", "\u00a0")}` : "")).join("; "), fora.length > 3 ? ` e mais ${fora.length - 3}` : ""]
            : problemas ? "Nada fora do ar. Há equipamento pedindo atenção." : "Tudo no ar."),
          sum.total ? h("p", { class: "muted" }, `${plural(sum.total, "equipamento", "equipamentos")}, disponibilidade média de ${avail(sum.avg)}, ${fmtDuration(sum.downtime)} fora do ar somando todos no período.`) : null),
        data.devices.length ? null : h("p", { class: "muted" }, "Cadastre os equipamentos na tela Equipamentos para acompanhá-los aqui."),
        mapaBox,
        groupBySiteFloor(data.devices).map(([site, floors]) => h("section", { class: "site" },
          h("div", { class: "dev dev-axis" }, h("h2", {}, site), h("span", { class: "dev-tipo", "aria-hidden": "true" }, "Tipo"), h("span", { class: "dev-piso", "aria-hidden": "true" }, "Piso"),
            h("span", { class: "tl-axis", "aria-hidden": "true" }, h("span", {}, fmtWhen(data.start)), h("span", {}, "agora")),
            h("span", { class: "dev-av", "aria-hidden": "true" }, "Disponível"), h("span", { "aria-hidden": "true" }, "Estado")),
          h("ul", { class: "devs" }, floors.flatMap(([, list]) => list.map(row))))),
        data.devices.length ? h("div", { class: "row rodape" }, h("div", { class: "tl-legend grow" }, ["online", "attention", "offline", "maint"].map((st) =>
          h("span", {}, h("i", { class: `sw tl-${st}` }), TL_LABEL[st]))), btnMapa) : null,
        h("p", { class: "muted small" }, "Disponibilidade é o tempo respondendo dividido pelo tempo medido. Manutenção e períodos sem verificação ficam de fora. Atualiza a cada 30 s."));
      if (foco && foco.isConnected) foco.focus({ preventScroll: true });
      ultimos = data.devices;
      mapa?.atualizar(montarMapa3d(ultimos));
    } catch (e) { if (e.message !== "401") put(screen, h("p", { class: "issue error" }, e.message)); }
  }
  holder.append(screen);
  body.append(holder);
  load();
}

/* ---------- auditoria ---------- */
// Nome do evento para quem lê. O código original (o mesmo da cópia em arquivo e syslog) fica na dica do texto.
const EVENTO = {
  login_ok: "entrou", login_fail: "falha ao entrar", logout: "saiu", account_locked: "conta bloqueada", access_denied: "acesso negado", rate_limited: "limite de requisições",
  password_changed: "senha trocada", password_change_fail: "falha ao trocar senha", user_created: "usuário criado", user_changed: "usuário alterado",
  topology_saved: "topologia salva", topology_deleted: "topologia excluída", import: "configuração importada", generate: "script gerado", compare: "comparação com o export", report: "relatório baixado",
  device_created: "equipamento cadastrado", device_updated: "equipamento alterado", device_deleted: "equipamento excluído",
  monitor_run: "verificação manual", snmp_read: "leitura SNMP", telemetry_collect: "coleta de telemetria",
};
async function auditView(body) {
  try {
    const rows = await api("/audit?limit=100");
    body.append(h("section", { class: "stack" }, h("h1", {}, "Auditoria"), h("p", { class: "muted" }, "Últimos 100 eventos."),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Quando", "Evento", "Usuário", "IP", "Detalhe"].map((t) => h("th", {}, t)))),
        h("tbody", {}, rows.map((r) => h("tr", { class: /fail|locked|denied|limited/.test(r.event) ? "ev-fail" : "" },
          h("td", {}, fmtTime(r.ts)), h("td", { title: r.event }, EVENTO[r.event] || r.event), h("td", { class: "mono" }, r.username || ""), h("td", { class: "mono" }, r.ip || ""), h("td", {}, r.detail || ""))))))));
  } catch (e) { if (e.message !== "401") body.append(h("p", { class: "issue error" }, e.message)); }
}

/* ---------- usuários (admin) ---------- */
function usersView(body) {
  const holder = h("div", { class: "stack" });
  const note = h("div", { "aria-live": "polite" });
  const fail = (e) => { if (e.message !== "401") put(note, h("p", { class: "issue error" }, e.message)); };

  async function load() {
    try {
      const rows = await api("/users");
      const patch = (u, change) => async () => {
        try { await api(`/users/${encodeURIComponent(u.username)}`, { method: "PATCH", body: change }); load(); } catch (e) { fail(e); load(); }
      };
      const userIn = h("input", { id: "nu", maxlength: "32", autocomplete: "off" });
      const passIn = h("input", { id: "np", type: "password", autocomplete: "new-password", minlength: "12", maxlength: "128" });
      const roleIn = h("select", { id: "nr" }, Object.keys(RANK).map((r) => h("option", { value: r }, PERFIL[r])));
      const mfaIn = h("input", { type: "checkbox", checked: true });
      put(holder,
        h("section", { class: "stack" }, h("h1", {}, "Usuários"),
          h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Usuário", "Perfil", "MFA", "Situação", ""].map((t) => h("th", {}, t)))),
            h("tbody", {}, rows.map((u) => h("tr", {},
              h("td", { class: "mono" }, u.username),
              h("td", {}, u.username === state.user ? PERFIL[u.role] || u.role : h("select", { "aria-label": `Perfil de ${u.username}`, onchange: (e) => patch(u, { role: e.target.value })() },
                Object.keys(RANK).map((r) => h("option", { value: r, selected: r === u.role }, PERFIL[r])))),
              h("td", {}, u.mfa ? "sim" : "não"),
              h("td", {}, !u.active ? h("span", { class: "badge warn" }, "desativado") : u.locked ? h("span", { class: "badge warn" }, "bloqueado") : "ativo"),
              h("td", { class: "actions" },
                u.locked ? h("button", { class: "ghost", onclick: patch(u, { unlock: true }) }, "Desbloquear") : null,
                u.username === state.user ? h("span", { class: "muted" }, "você") :
                  h("button", { class: "ghost", onclick: patch(u, { active: !u.active }) }, u.active ? "Desativar" : "Reativar"))))))),
          h("p", { class: "muted" }, "Usuário não é apagado, só desativado, para a trilha de auditoria continuar apontando para alguém. Desativar ou mudar o perfil derruba as sessões abertas.")),
        h("section", { class: "stack-s" }, h("h2", {}, "Novo usuário"),
          h("div", { class: "row" }, h("label", { for: "nu" }, "Usuário", userIn), h("label", { for: "np" }, "Senha inicial (mín. 12)", passIn), h("label", { for: "nr" }, "Perfil", roleIn)),
          h("div", { class: "actions" }, h("label", { class: "check" }, mfaIn, "Autenticador (obrigatório para operador e admin)"),
            h("button", { class: "primary", onclick: async () => {
              try {
                const r = await api("/users", { method: "POST", body: { username: userIn.value.trim(), password: passIn.value, role: roleIn.value, mfa: mfaIn.checked } });
                passIn.value = "";
                put(note, h("div", { class: "banner stack" },
                  h("p", {}, `Usuário ${r.username} criado. Entregue a senha inicial por um canal seguro e peça para trocar na aba Conta.`),
                  r.totp_secret ? [h("p", {}, "Chave do autenticador (aparece só agora, não fica visível depois):"), h("pre", { tabindex: "0" }, r.totp_secret), h("pre", { tabindex: "0" }, r.totp_uri)] : null,
                  h("div", {}, h("button", { onclick: () => put(note) }, "Já cadastrei, esconder"))));
                load();
              } catch (e) { fail(e); }
            } }, "Criar"))));
    } catch (e) { fail(e); }
  }
  body.append(h("div", { class: "stack" }, note, holder));
  load();
}

/* ---------- conta ---------- */
function contaView(body) {
  const cur = h("input", { id: "pc", type: "password", autocomplete: "current-password" });
  const nw = h("input", { id: "pn", type: "password", autocomplete: "new-password", minlength: "12", maxlength: "128" });
  const again = h("input", { id: "pr", type: "password", autocomplete: "new-password" });
  const msg = h("p", { "aria-live": "polite" });
  body.append(h("section", { class: "stack narrow" }, h("h1", {}, "Trocar minha senha"),
    h("form", { class: "stack", onsubmit: async (e) => {
      e.preventDefault();
      msg.className = "err";
      if (nw.value !== again.value) { msg.textContent = "A nova senha e a repetição não conferem."; return; }
      try {
        await api("/auth/password", { method: "POST", body: { current: cur.value, new: nw.value } });
        cur.value = nw.value = again.value = "";
        msg.className = "muted"; msg.textContent = "Senha trocada. As outras sessões abertas com a senha antiga foram encerradas.";
      } catch (err) { if (err.message !== "401") msg.textContent = err.message; }
    } },
      h("label", { for: "pc" }, "Senha atual", cur), h("label", { for: "pn" }, "Nova senha (mínimo 12 caracteres)", nw), h("label", { for: "pr" }, "Repita a nova senha", again),
      msg, h("div", {}, h("button", { class: "primary", type: "submit" }, "Trocar senha")))));
}

/* ---------- início ---------- */
// Se o cookie de sessão ainda vale, /auth/me devolve o perfil e a tela abre direto; senão, mostra o login.
(async () => {
  if (root.dataset?.demo === "portas") { portsDemo(); return; }
  try { const me = await api("/auth/me"); state.role = me.role; state.user = me.username; state.vendors = await api("/vendors"); } catch (_) { state.role = null; }
  render();
})();
