// Testa a lógica pura do app.js sem navegador: arrastar e soltar, Desfazer, importação e payload.
// Uso: node tests/js/ui_logic.js app/static/app.js   (chamado por tests/test_ui_logic.py)
"use strict";
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const ctx = vm.createContext({
  console,
  document: { getElementById: () => ({ replaceChildren() {} }) },
  fetch: () => new Promise(() => {}),  // a inicialização fica esperando para sempre: nada de DOM nos testes
  URL, Blob: class {},
});
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const run = (code) => vm.runInContext(code, ctx);
let n = 0;
const test = (name, fn) => { fn(); n++; };

test("acesso recebe a VLAN e Desfazer volta", () => {
  run("state.cfg = example(); undo.length = 0;");
  assert.strictEqual(run("dropVlan(state.cfg.ports[1], '30')"), "Porta 2 agora na VLAN 30.");
  assert.strictEqual(run("state.cfg.ports[1].access_vlan"), "30");
  assert.strictEqual(run("undo.length"), 1);
  run("const u = undo.pop(); Object.assign(u.port, u.before);");
  assert.strictEqual(run("state.cfg.ports[1].access_vlan"), 10);
});

test("tronco soma a VLAN sem repetir", () => {
  run("state.cfg = example(); state.cfg.ports[4].trunk_vlans = '10,20'; undo.length = 0;");
  assert.strictEqual(run("dropVlan(state.cfg.ports[4], '30')"), "VLAN 30 somada ao tronco da porta 5.");
  assert.strictEqual(run("state.cfg.ports[4].trunk_vlans"), "10,20,30");
  assert.match(run("dropVlan(state.cfg.ports[4], '30')"), /já leva a VLAN 30/);
  assert.strictEqual(run("undo.length"), 1);  // recusa não entra no Desfazer
});

test("tronco vazio recebe a primeira VLAN", () => {
  run("state.cfg = example(); state.cfg.ports[4].trunk_vlans = ''; undo.length = 0;");
  run("dropVlan(state.cfg.ports[4], '20')");
  assert.strictEqual(run("state.cfg.ports[4].trunk_vlans"), "20");
});

test("WAN, desativada, mesma VLAN e VLAN inexistente são recusadas sem mudar nada", () => {
  run("state.cfg = example(); state.cfg.ports.push({ number: 6, role: 'disabled', access_vlan: '', trunk_vlans: '' }); undo.length = 0;");
  const before = run("JSON.stringify(state.cfg)");
  assert.match(run("dropVlan(state.cfg.ports[0], '10')"), /porta 1 é WAN/);
  assert.match(run("dropVlan(state.cfg.ports[5], '10')"), /porta 6 é Desativada/);
  assert.match(run("dropVlan(state.cfg.ports[1], '10')"), /já está na VLAN 10/);
  assert.match(run("dropVlan(state.cfg.ports[1], '99')"), /VLAN 99 não existe/);
  assert.match(run("dropVlan(state.cfg.ports[1], '<img src=x>')"), /não existe/);  // texto qualquer arrastado de fora
  assert.strictEqual(run("JSON.stringify(state.cfg)"), before);
  assert.strictEqual(run("undo.length"), 0);
});

test("Desfazer guarda no máximo 20 passos", () => {
  run("state.cfg = example(); undo.length = 0;");
  run("for (let i = 0; i < 25; i++) dropVlan(state.cfg.ports[1], i % 2 ? '10' : '20');");
  assert.strictEqual(run("undo.length"), 20);
});

test("importação recusa arquivo que não é topologia ou grande demais", () => {
  assert.throws(() => run("fromConfig({ foo: 1 })"), /não é uma topologia/);
  assert.throws(() => run("fromConfig(null)"), /não é uma topologia/);
  assert.throws(() => run("fromConfig({ vlans: Array(65).fill({}), ports: [] })"), /grande demais/);
  assert.throws(() => run("fromConfig({ vlans: [], ports: Array(49).fill({}) })"), /grande demais/);
});

test("importação limpa campos: só os conhecidos, com tamanho limitado e valores seguros", () => {
  const c = run(`fromConfig({
    hostname: "H".repeat(100), timezone: "Europe/Paris", admin_user: "admin", isolate_vlans: "true", senha: "x",
    vlans: [{ id: 10, name: "A", subnet: "10.0.0.0/24", gateway: "10.0.0.1", dhcp: false, is_mgmt: 1, extra: "x" }],
    ports: [{ number: 1, role: "root" }, { number: 2, role: "trunk", trunk_vlans: [10, 20] }, { number: 3, role: "trunk", trunk_vlans: "10" }],
  })`);
  assert.strictEqual(c.hostname.length, 63);
  assert.strictEqual(c.timezone, "America/Fortaleza");  // fuso fora da lista volta ao padrão
  assert.strictEqual(c.isolate_vlans, false);  // só true booleano liga
  assert.strictEqual(c.senha, undefined);
  assert.strictEqual(c.vlans[0].extra, undefined);
  assert.strictEqual(c.vlans[0].is_mgmt, false);
  assert.strictEqual(c.vlans[0].dhcp, false);
  assert.strictEqual(c.ports[0].role, "disabled");  // função desconhecida vira desativada
  assert.strictEqual(c.ports[1].trunk_vlans, "10,20");
  assert.strictEqual(c.ports[2].trunk_vlans, "");  // tronco que não é lista é descartado
});

test("payload converte o formulário para o formato da API", () => {
  run("state.cfg = example(); state.cfg.ports[1].access_vlan = '30'; state.cfg.ports[4].trunk_vlans = ' 10, 20 ,,30 ';");
  const p = JSON.parse(run("JSON.stringify(payload())"));
  assert.deepStrictEqual(p.ports[1], { number: 2, role: "access", access_vlan: 30, trunk_vlans: [] });
  assert.deepStrictEqual(p.ports[4], { number: 5, role: "trunk", access_vlan: null, trunk_vlans: [10, 20, 30] });
  assert.deepStrictEqual(p.ports[0], { number: 1, role: "wan", access_vlan: null, trunk_vlans: [] });
  assert.strictEqual(p.vlans[0].zone, null);
  assert.strictEqual(p.isolate_vlans, false);
});

test("exportar e importar devolve a mesma topologia", () => {
  run("state.cfg = example(); state.cfg.isolate_vlans = true;");
  const before = run("JSON.stringify(payload())");
  assert.strictEqual(run("state.cfg = fromConfig(JSON.parse(JSON.stringify(payload()))); JSON.stringify(payload())"), before);
});

test("contadores por estado e manutenção", () => {
  run(`globalThis.D = [{status:"online",maintenance:false,site:"A",floor:"1"},{status:"offline",maintenance:true,site:"B",floor:"2"},
       {status:"attention",maintenance:false,site:"A",floor:"2"},{status:"no_ip",maintenance:false,site:"",floor:""}]`);
  assert.deepStrictEqual(JSON.parse(run("JSON.stringify(countByStatus(D))")), { online: 1, attention: 1, offline: 1, maintenance: 1 });
});

test("filtro por sede e piso", () => {
  assert.strictEqual(run("filterDevices(D, 'A', '').length"), 2);
  assert.strictEqual(run("filterDevices(D, 'A', '2').length"), 1);
  assert.strictEqual(run("filterDevices(D, '', '').length"), 4);
  assert.deepStrictEqual(JSON.parse(run("JSON.stringify(sitesAndFloors(D))")), { sites: ["A", "B"], floors: ["1", "2"] });
});

test("rótulos de estado em português", () => {
  assert.strictEqual(run("STATUS_LABEL.attention"), "atenção");
  assert.strictEqual(run("STATUS_LABEL.no_ip"), "sem IP");
});

test("resumo da comparação avisa para não aplicar quando há conflito", () => {
  assert(run("compareSummary({conflito:2, atencao:0})").startsWith("Não aplique"));
  assert(run("compareSummary({conflito:0, atencao:1})").includes("atenção"));
  assert(run("compareSummary({conflito:0, atencao:0})").startsWith("Nenhum conflito"));
});

test("leitura local compara apenas hostname e SVIs", () => {
  const rows = run('inspectCisco("hostname R1\\ninterface Vlan10\\nsecret segredo", example()).join(" ")');
  assert(rows.includes("R1") && rows.includes("20, 30") && !rows.includes("segredo"));
});

test("triagem ignora manutenção e equipamentos online", () => {
  assert.strictEqual(run('triage([{name:"R2", status:"offline", maintenance:true}, {name:"R1", status:"online"}]).length'), 0);
  assert(run('triage([{name:"R3", status:"offline"}])[0]').includes("R3"));
});

test("fila operacional prioriza offline, duração e filtro de manutenção", () => {
  const result = run(`activeIncidents([
    {name:"A",status:"attention",status_since:"2026-11-25T10:00:00"},
    {name:"B",status:"offline",status_since:"2026-11-25T12:00:00+00:00"},
    {name:"C",status:"offline",status_since:"2026-11-25T08:00:00-03:00"},
    {name:"D",status:"offline",maintenance:true}, {name:"E",status:"unchecked"},
    {name:"F",status:"offline"}
  ], Date.parse("2026-11-25T12:05:00Z")).map(x=>x.device.name+"="+x.minutes).join(",")`);
  assert.strictEqual(result, "C=65,B=5,F=null,A=125");
});

test("taxa com contador de 64 bits e leituras descontinuadas", () => {
  assert.strictEqual(run('portMbps("90071992547409920","90071992559909920",10)'), 10);
  assert.strictEqual(run('portMbps("100","50",10)'), null);
  assert.strictEqual(run('portMbps(null,"50",10)'), null);
  assert.strictEqual(run('portMbps("20","50",-1)'), null);
  assert.strictEqual(run('portMbps("20","20",10)'), 0);
});

test("painel: linha do tempo em retângulos proporcionais ao período", () => {
  const r = run(`timelineRects([
    {status:"online", start:"2026-11-26T00:00:00Z", end:"2026-11-26T06:00:00Z"},
    {status:"offline", start:"2026-11-26T06:00:00Z", end:"2026-11-26T12:00:00Z"},
    {status:"online", start:"2026-11-26T12:00:00Z", end:"2026-11-26T12:00:00Z"}],
    "2026-11-26T00:00:00Z", "2026-11-27T00:00:00Z", 600)`);
  assert.strictEqual(JSON.stringify(r.map((x) => [x.status, x.x, x.w])), JSON.stringify([["online", 0, 150], ["offline", 150, 150]]));  // trecho vazio some
  assert.strictEqual(run('timelineRects([], "2026-11-26T00:00:00Z", "2026-11-26T00:00:00Z", 600).length'), 0);
});

test("cor de cabo segue a ordem das VLANs, repete depois da oitava e fica neutra para VLAN inexistente", () => {
  run("state.cfg = example();");
  assert.strictEqual(run("[10, '20', ' 30 '].map(vlanCor).join()"), "v0,v1,v2");
  assert.strictEqual(run("vlanCor(99)"), "vx");
  run("state.cfg.vlans = Array.from({ length: 9 }, (_, i) => ({ id: i + 1 }));");
  assert.strictEqual(run("vlanCor(9)"), "v0");
  assert.strictEqual(run("trunkIds({ trunk_vlans: '10, 20,,30' }).join()"), "10,20,30");
});

test("recomendações: título curto antes de ': ' e o resto como detalhe", () => {
  assert.strictEqual(run('JSON.stringify(splitNote("Serviço ftp ligado (padrão de fábrica): FTP (senha em texto puro). Desligue em /ip service."))'),
    JSON.stringify(["Serviço ftp ligado (padrão de fábrica)", "FTP (senha em texto puro). Desligue em /ip service."]));
  assert.strictEqual(run('JSON.stringify(splitNote("ether5 não tem VLAN definida no export."))'), JSON.stringify(["ether5 não tem VLAN definida no export.", ""]));
});

test("mapa 3D: um prédio por sede, térreo embaixo e blocos em grade no piso de cada equipamento", () => {
  const m = JSON.parse(run(`JSON.stringify(montarMapa3d([
    {name:"A", site:"Matriz", floor:"2", status:"online"}, {name:"B", site:"Matriz", floor:"T", status:"offline"},
    {name:"C", site:"Matriz", floor:"T", status:"online"}, {name:"D", site:"Filial", floor:"1", status:"attention"}]))`));
  assert.deepStrictEqual(m.sedes.map((s) => s.nome), ["Matriz", "Filial"]);
  assert.deepStrictEqual(m.sedes[0].pisos.map((p) => p.nome), ["Piso T", "Piso 2"]);
  const y = Object.fromEntries(m.blocos.map((b) => [b.name, b.y]));
  assert.ok(y.B === 0 && y.C === 0 && y.A > 0, "térreo no chão, piso 2 acima");
  assert.ok(m.sedes[0].x < m.sedes[1].x, "sedes lado a lado");
  assert.ok(m.blocos.every((b) => Math.abs(b.x) <= m.largura / 2), "conjunto centrado na origem");
  assert.strictEqual(run("montarMapa3d([]).blocos.length"), 0);
});

test("painel: resumo ignora quem não tem medição e não conta manutenção como fora do ar", () => {
  const s = run(`fleetSummary([{availability:100, status:"online", downtime_seconds:0},
    {availability:90, status:"offline", downtime_seconds:3600},
    {availability:null, status:"no_ip"},
    {availability:50, status:"offline", maintenance:true, downtime_seconds:7200}])`);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(s)), { total: 4, avg: 80, down: 1, downtime: 10800 });
  assert.strictEqual(run("fleetSummary([]).avg"), null);
});

test("painel: agrupa por sede e piso, com rótulo para vazio", () => {
  const g = run(`JSON.stringify(groupBySiteFloor([{name:"A",site:"Matriz",floor:"1"},{name:"B",site:"",floor:""},{name:"C",site:"Matriz",floor:"1"}]))`);
  assert.strictEqual(g, JSON.stringify([["Matriz", [["1", [{name:"A",site:"Matriz",floor:"1"},{name:"C",site:"Matriz",floor:"1"}]]]],
    ["Sem sede", [["Sem piso", [{name:"B",site:"",floor:""}]]]]]));
});

test("painel: duração legível", () => {
  assert.strictEqual(run("fmtDuration(0)"), "0 min");
  assert.strictEqual(run("fmtDuration(30)"), "menos de 1 min");
  assert.strictEqual(run("fmtDuration(3900)"), "1 h 5 min");
  assert.strictEqual(run("fmtDuration(90000)"), "1 d 1 h");
});

test("SOC: rede de origem por /24 e /64", () => {
  assert.strictEqual(run('srcNetwork("203.0.113.9")'), "203.0.113.0/24");
  assert.strictEqual(run('srcNetwork("2001:db8:1:2:3:4:5:6")'), "2001:db8:1:2::/64");
});

test("SOC: grafo de fluxo conta, junta o excedente em 'outras' e liga origem-firewall-destino", () => {
  const g = run(`JSON.stringify(flowGraph([
    {src:"203.0.113.1", firewall:"192.0.2.1", interface:"igb0", dst:"10.0.0.10", dport:22, action:"block"},
    {src:"203.0.113.2", firewall:"192.0.2.1", interface:"igb0", dst:"10.0.0.10", dport:22, action:"block"},
    {src:"198.51.100.7", firewall:"192.0.2.1", interface:"igb0", dst:"10.0.0.10", dport:443, action:"pass"},
    {src:"192.0.2.99", firewall:"192.0.2.1", interface:"igb0", dst:"10.0.0.20", dport:null, action:"block"}], 2))`);
  const r = JSON.parse(g);
  assert.deepStrictEqual(r.sources.map((t) => [t.key, t.count]), [["203.0.113.0/24", 2], ["outras", 2]]);
  assert.deepStrictEqual(r.fws.map((t) => [t.key, t.block, t.pass]), [["192.0.2.1 / igb0", 3, 1]]);
  assert.deepStrictEqual(r.dsts.map((t) => t.key), ["10.0.0.10:22", "outras"]);
  const pass = r.links.filter((l) => l.kind === "pass");
  assert.deepStrictEqual(pass.map((l) => [l.side, l.a, l.b]), [["in", "outras", "192.0.2.1 / igb0"], ["out", "192.0.2.1 / igb0", "outras"]]);
  assert.strictEqual(r.links[r.links.length - 1].kind, "pass");  // permitido por último, por cima do bloqueado
});

test("SOC: demonstração só usa faixas de documentação (RFC 5737)", () => {
  const ev = JSON.parse(run("JSON.stringify(demoSocEvents(0))"));
  assert.ok(ev.length > 0 && ev.every((e) => /^(192\.0\.2|198\.51\.100|203\.0\.113)\./.test(e.src)));
  assert.ok(ev.some((e) => e.action === "pass") && ev.some((e) => e.action === "block"));
});

test("cena 3D liga acesso a 1 VLAN, tronco a várias e ignora VLAN inexistente", () => {
  run("state.cfg = example(); state.cfg.ports[4].trunk_vlans = '10,20,99';");
  const c = JSON.parse(run("JSON.stringify(montarCena(state.cfg))"));
  assert.strictEqual(c.portas.length, run("state.cfg.ports.length"));
  const de = (porta) => c.ligacoes.filter((l) => l.porta === porta).map((l) => l.vlan);
  assert.deepStrictEqual(de(2), [10]);
  assert.deepStrictEqual(de(5), [10, 20]);  // 99 não existe: sem linha solta
  assert.deepStrictEqual(de(1), []);        // WAN não liga a VLAN
  assert.ok(Math.abs(c.portas[0].x + c.portas[c.portas.length - 1].x) < 1e-9);  // centralizado
  assert.match(c.resumo, /portas, 3 VLANs/);
});

test("SOC: IPv6 abreviado agrupa no /64 certo (BUG-010)", () => {
  assert.strictEqual(run('srcNetwork("2001:db8::1")'), "2001:db8:0:0::/64");
  assert.strictEqual(run('srcNetwork("2001:db8:a:b::5")'), "2001:db8:a:b::/64");
  assert.strictEqual(run('srcNetwork("fe80::1")'), "fe80:0:0:0::/64");
  assert.strictEqual(run('srcNetwork("2001:0db8:0001:0002:0:0:0:1")'), "2001:db8:1:2::/64");
});

console.log(`ok ${n}`);
