// Vista 3D da topologia (só leitura), aberta pelo botão "Ver em 3D". O equipamento na bancada: cada porta com seu cabo,
// na cor da VLAN, indo até a plaqueta daquela VLAN. O tronco leva um fio por VLAN. Recebe a cena pronta de montarCena().
import { abrirPalco, caixaMacia, saida, trecho } from "./base3d.js";

export function abrir(container, cena, cor) {
  const P = abrirPalco(container, { classe: "view3d", altura: 440, rotulo: cena.resumo, dir: [0, 0.6, 1] });
  if (!P) return null;
  container.replaceChildren(P.palco);
  const { THREE, grupo } = P, lixo = [];
  const g = (x) => { lixo.push(x); return x; };
  const mat = (c, extra = {}) => g(new THREE.MeshStandardMaterial({ color: new THREE.Color(c), roughness: 0.62, metalness: 0, ...extra }));
  const peca = (geo, m, x, y, z, pai = grupo) => { const o = new THREE.Mesh(geo, m); o.position.set(x, y, z); o.castShadow = o.receiveShadow = true; pai.add(o); return o; };

  // Chassi com as portas na frente
  const L = cena.largura + 0.9, FRENTE = 0.8;
  peca(g(caixaMacia(L, 0.92, 1.6, 0.07)), mat(cor("--chassi"), { roughness: 0.5, metalness: 0.15 }), 0, 0.56, 0);
  const pe = g(new THREE.CylinderGeometry(0.1, 0.1, 0.1, 16)), preto = mat(cor("--jack"));
  for (const x of [-L / 2 + 0.3, L / 2 - 0.3]) for (const z of [-0.5, 0.5]) peca(pe, preto, x, 0.05, z);
  const vao = g(caixaMacia(0.5, 0.42, 0.1, 0.03)), plugue = g(caixaMacia(0.32, 0.28, 0.42, 0.04)), bota = g(new THREE.CylinderGeometry(0.075, 0.12, 0.24, 14)), claro = mat("#F1F3F4", { roughness: 0.4 });
  bota.rotateX(Math.PI / 2);
  const led = g(new THREE.BoxGeometry(0.09, 0.05, 0.02)), aceso = g(new THREE.MeshBasicMaterial({ color: 0x4caf6a })), apagado = mat(cor("--muted"));

  // Plaquetas das VLANs na bancada, em ordem; a cor é a mesma das tabelas e da vista 2D
  const Z = 4.4, n = cena.vlans.length, passo = Math.max(1.9, Math.min(Math.max(3, (L / n) * 0.75), L / Math.max(1, n)));
  const corDe = new Map(cena.vlans.map((v, i) => [v.id, cor(`--v${i % 8}`)])), xDe = new Map(cena.vlans.map((v, i) => [v.id, (i - (n - 1) / 2) * passo]));
  const placa = g(caixaMacia(1.25, 0.16, 0.6, 0.05));
  const placas = cena.vlans.map((v) => ({
    o: peca(placa, mat(corDe.get(v.id)), xDe.get(v.id), 0.08, Z),
    t: P.etiqueta(`VLAN ${v.id}`, "view3d-vlan", new THREE.Vector3(xDe.get(v.id), 0, Z + 0.42), "-50%, 0"),
    s: P.etiqueta(v.nome + (v.mgmt ? " (gerência)" : ""), "view3d-nome", new THREE.Vector3(xDe.get(v.id), 0, Z + 0.42), "-50%, 20px"),
  }));

  // Um cabo: sai reto da porta, cai na bancada e segue até a plaqueta. chegadas espalha os cabos na borda dela.
  const chegou = new Map(), total = new Map();
  cena.ligacoes.forEach((l) => total.set(l.vlan, (total.get(l.vlan) || 0) + 1));
  const V = (x, y, z) => new THREE.Vector3(x, y, z);
  const cabos = [];
  function cabo(pontos, raio, c, ordem) {
    const curva = new THREE.CatmullRomCurve3(pontos, false, "centripetal"), geo = g(new THREE.TubeGeometry(curva, 72, raio, 10));
    const o = peca(geo, mat(c, { roughness: 0.45 }), 0, 0, 0);
    cabos.push({ geo, n: geo.index.count, ordem, o });
  }
  const conectores = [];
  cena.portas.forEach((p, k) => {
    const x = p.x, y = 0.56;
    peca(vao, preto, x, y, FRENTE - 0.03).castShadow = false;
    P.etiqueta(String(p.numero), "view3d-porta", V(x, 1.04, 0.72), "-50%, -100%");
    const usa = p.papel === "wan" || p.vlans.length > 0;
    const l = new THREE.Mesh(led, usa ? aceso : apagado); l.position.set(x, y + 0.31, FRENTE + 0.005); grupo.add(l);
    if (!usa) return;
    const cx = new THREE.Group(); cx.position.set(x, y, FRENTE + 0.12); grupo.add(cx);
    peca(plugue, claro, 0, 0, 0, cx); peca(bota, claro, 0, 0, 0.3, cx);
    conectores.push({ o: cx, z: cx.position.z, ordem: k });
    const z0 = FRENTE + 0.5;
    if (p.papel === "wan") { cabo([V(x, y, z0), V(x, y - 0.05, z0 + 0.35), V(x - 0.5, 0.1, z0 + 1), V(-L / 2 - 1.4, 0.08, z0 + 1.1), V(-L / 2 - 2.6, 0.08, 0.6)], 0.075, cor("--ink"), k); return; }
    const m = p.vlans.filter((id) => xDe.has(id)), fino = p.papel === "trunk";
    m.forEach((id, i) => {
      const q = chegou.get(id) || 0; chegou.set(id, q + 1);
      const t = total.get(id), dx = t > 1 ? ((q / (t - 1)) - 0.5) * Math.min(0.95, 0.24 * (t - 1)) : 0, lado = fino ? (i - (m.length - 1) / 2) * 0.09 : 0;
      const r = fino ? 0.04 : 0.075, xf = xDe.get(id) + dx, alt = r + 0.01 + (k % 3) * 0.05;
      cabo([V(x + lado * 0.6, y, z0), V(x + lado, y - 0.06, z0 + 0.35), V(x + lado * 1.6, alt + 0.02, z0 + 0.95), V((x + xf) / 2 + lado, alt, (z0 + Z) / 2 + 0.35), V(xf, r + 0.02, Z - 0.75), V(xf, 0.09, Z - 0.25)], r, corDe.get(id), k);
    });
  });
  if (cena.portas.some((p) => p.papel === "wan")) P.etiqueta("internet", "view3d-nome", V(-L / 2 - 2.6, 0.1, 0.5), "-50%, -130%");
  const nome = P.etiqueta(cena.hostname, "view3d-host", V(0, 1.06, -0.55), "-50%, -100%");

  // Entrada, uma vez (1,4 s): os cabos correm da porta até a VLAN e o conector encaixa. Com "reduzir movimento", abre pronto.
  P.enquadrar([0.86, 0.76]);
  const N = Math.max(1, cena.portas.length - 1);
  P.controles.enabled = false;
  P.animar(1400, (t) => {
    P.posicionar(1 + 0.16 * (1 - saida(trecho(t, 0, 0.9))));
    for (const c of conectores) { const a = (c.ordem / N) * 0.3; c.o.position.z = c.z + 0.5 * (1 - saida(trecho(t, a, a + 0.25))); }
    for (const c of cabos) { const a = 0.08 + (c.ordem / N) * 0.3; const k = saida(trecho(t, a, a + 0.6)); c.geo.setDrawRange(0, Math.floor((c.n / 3) * k) * 3); c.o.visible = k > 0; }
    placas.forEach((q, i) => { const k = saida(trecho(t, 0.35 + (i / Math.max(1, n)) * 0.2, 0.8 + (i / Math.max(1, n)) * 0.2)); q.o.position.y = 0.08 + 0.35 * (1 - k); q.t.alfa = q.s.alfa = k; });
    nome.alfa = saida(trecho(t, 0.1, 0.5));
  }, () => { P.controles.enabled = true; });
  P.desenhar();

  return {
    vistaFrontal() { P.posicionar(); P.desenhar(); },
    destroy() { P.destruir(); lixo.forEach((x) => x.dispose()); },
  };
}
