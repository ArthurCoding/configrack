// Mapa 3D do Painel (sob demanda, botão "Mapa 3D"). Cada sede é um prédio aberto com seus pisos, e cada equipamento tem a forma
// do que é (switch, roteador, access point, servidor, firewall). No ar, ele é neutro; só o problema ganha cor e nome.
// Só lê o que o Painel já carregou (montarMapa3d em app.js). A lista continua sendo a fonte completa e acessível.
import { abrirPalco, caixaMacia, saida, trecho } from "./base3d.js";

const ALTO = 0.42;
const ROTULO = { online: "no ar", attention: "atenção", offline: "fora do ar", no_ip: "sem IP", unchecked: "não verificado" };

export function abrir(container, mapa, cor, { aoPassar = () => {}, aoEscolher = () => {} } = {}) {
  const P = abrirPalco(container, { classe: "mapa3d", altura: 420, rotulo: "", dir: [0.2, 0.4, 1] });
  if (!P) return null;
  const { THREE, grupo, canvas, palco } = P;
  canvas.tabIndex = 0;
  const dica = document.createElement("div");
  dica.className = "mapa3d-dica"; dica.hidden = true;
  palco.append(dica);
  const ajuda = document.createElement("p");
  ajuda.className = "muted small mapa3d-ajuda";
  ajuda.textContent = "Arraste para girar, role para aproximar. Clique num equipamento para ir até ele na lista.";
  container.replaceChildren(palco, ajuda);

  const fixas = [], fixa = (x) => { fixas.push(x); return x; };
  let daVez = [];  // geometrias e materiais de cada montagem: liberados quando o mapa é refeito (a cada 30 s)
  const temp = (x) => { daVez.push(x); return x; };
  // Formas reconhecíveis e simples; a base de todas fica em y = 0
  const base = (geo, y) => { geo.translate(0, y, 0); return fixa(geo); };
  const F = {
    chato: base(caixaMacia(0.92, 0.17, 0.6, 0.03), 0.085), portas: base(new THREE.BoxGeometry(0.72, 0.07, 0.02), 0.085),
    caixa: base(caixaMacia(0.72, 0.2, 0.52, 0.05), 0.1), antena: base(new THREE.CylinderGeometry(0.022, 0.028, 0.46, 8), 0.4),
    disco: base(new THREE.CylinderGeometry(0.34, 0.38, 0.13, 36), 0.065), torre: base(caixaMacia(0.46, 0.82, 0.6, 0.04), 0.41), baia: base(new THREE.BoxGeometry(0.3, 0.05, 0.02), 0),
    outro: base(caixaMacia(0.6, 0.36, 0.6, 0.06), 0.18), base: fixa(new THREE.CylinderGeometry(0.62, 0.62, 0.02, 40)), haste: base(new THREE.CylinderGeometry(0.018, 0.018, 1, 8), 0.5), poste: base(new THREE.BoxGeometry(0.05, 1, 0.05), 0.5),
  };
  const FORMA = {
    switch: [["chato", "corpo"], ["portas", "escuro", 0, 0, 0.301]], firewall: [["chato", "corpo"], ["portas", "escuro", 0, 0, 0.301], ["chato", "corpo", 0, 0.19, 0]],
    roteador: [["caixa", "corpo"], ["antena", "escuro", -0.24, 0, -0.18], ["antena", "escuro", 0.24, 0, -0.18]], "access-point": [["disco", "corpo"]],
    servidor: [["torre", "corpo"], ["baia", "escuro", 0, 0.62, 0.301], ["baia", "escuro", 0, 0.5, 0.301], ["baia", "escuro", 0, 0.38, 0.301]], outro: [["outro", "corpo"]],
  };

  let blocos = new Map(), lajes = [], alvo = null, avisados = new Set(), sinal = null;
  const problema = (b) => !b.maintenance && (b.status === "offline" || b.status === "attention");

  function construir(m) {
    grupo.clear(); daVez.forEach((x) => x.dispose()); daVez = []; blocos = new Map(); lajes = []; P.limparEtiquetas();
    const std = (c, extra) => temp(new THREE.MeshStandardMaterial({ color: new THREE.Color(c), roughness: 0.6, ...extra }));
    const piso = std(cor("--laje")), pisoAlto = std(cor("--laje"), { transparent: true, opacity: 0.62, depthWrite: false }), escuro = std(cor("--jack")), metal = std(cor("--chassi-line"));
    for (const s of m.sedes) {
      const lado = s.largura, meio = lado / 2 - 0.08;
      const laje = temp(caixaMacia(lado, lado, 0.1, 0.06)); laje.rotateX(-Math.PI / 2);
      s.pisos.forEach((p, k) => {
        const g = new THREE.Group(); g.position.set(s.x, p.y - ALTO / 2 - 0.05, 0); grupo.add(g);
        const o = new THREE.Mesh(laje, k ? pisoAlto : piso); o.receiveShadow = true; o.castShadow = !k;  // o piso de cima deixa ver o de baixo
        g.add(o);
        if (k) for (const [x, z] of [[-meio, -meio], [meio, -meio], [-meio, meio], [meio, meio]]) {  // postes até o piso de baixo
          const q = new THREE.Mesh(F.poste, metal), h = p.y - s.pisos[k - 1].y - 0.1; q.scale.y = h; q.position.set(x, -h - 0.05, z); q.castShadow = true; g.add(q);
        }
        const t = s.pisos.length > 1 ? P.etiqueta(p.nome, "mapa3d-piso", new THREE.Vector3(s.x - lado / 2 - 0.12, p.y - 0.2, lado / 2), "-100%, -50%") : null;
        lajes.push({ o: g, y: g.position.y, k, x: s.x, t });
      });
      P.etiqueta(s.nome, "mapa3d-sede", new THREE.Vector3(s.x, -ALTO / 2 - 0.1, lado / 2 + 0.12), "-50%, 6px");
    }
    for (const b of m.blocos) {
      const ruim = problema(b), c = b.status === "offline" ? "--err" : "--pass";
      const corpo = std(ruim ? cor(c) : b.maintenance || b.status === "no_ip" || b.status === "unchecked" ? cor("--off") : cor("--corpo"), { emissive: 0x000000 });
      const o = new THREE.Group(); o.position.set(b.x, b.y - ALTO / 2, b.z); o.userData = { ...b };
      for (const [f, mt, x = 0, y = 0, z = 0] of FORMA[b.kind] || FORMA.outro) {
        const q = new THREE.Mesh(F[f], mt === "corpo" ? corpo : escuro); q.position.set(x, y, z); q.castShadow = q.receiveShadow = true; o.add(q);
      }
      let marca = null;
      if (ruim) {  // uma haste leva o nome para cima da cena: dá para ler sem passar o mouse
        const mc = temp(new THREE.MeshBasicMaterial({ color: new THREE.Color(cor(c)) })), alto = b.status === "offline" ? 1.25 : 0.95;
        const haste = new THREE.Mesh(F.haste, mc); haste.position.y = 0.15; haste.scale.y = alto; o.add(haste);
        const anel = new THREE.Mesh(F.base, temp(new THREE.MeshBasicMaterial({ color: new THREE.Color(cor(c)), transparent: true, opacity: 0.22 }))); anel.position.y = 0.012; o.add(anel);
        const t = P.etiqueta(b.name, `mapa3d-alerta${b.status === "attention" ? " atencao" : ""}`, new THREE.Vector3(b.x, b.y - ALTO / 2 + 0.15 + alto, b.z));
        marca = { haste, anel, t, alto };
      }
      grupo.add(o);
      blocos.set(b.name, { o, corpo, marca, y: o.position.y, dados: b });
    }
    const fora = m.blocos.filter((b) => b.status === "offline" && !b.maintenance).length;
    canvas.setAttribute("aria-label", `Mapa 3D: ${m.sedes.length} sede(s), ${m.blocos.length} equipamento(s), ${fora} fora do ar. A lista abaixo tem os mesmos dados.`);
  }

  // Quem acabou de cair chama atenção com três ondas e para. Quem já estava caído fica marcado, sem piscar.
  function chamar(nomes) {
    P.parar(sinal); sinal = null;
    const alvos = nomes.map((n) => blocos.get(n)?.marca).filter(Boolean);
    if (!alvos.length || P.calmo) return;
    sinal = P.animar(3600, (t) => {
      const f = t >= 1 ? 0 : (t * 3) % 1;
      alvos.forEach((m) => { m.anel.scale.set(1 + f * 0.7, 1, 1 + f * 0.7); m.anel.material.opacity = t >= 1 ? 0.22 : 0.5 * (1 - f); });
    }, () => { sinal = null; });
  }
  const fora = () => [...blocos].filter(([, b]) => b.dados.status === "offline" && !b.dados.maintenance).map(([n]) => n);

  function comecar() {
    construir(mapa); P.enquadrar([0.92, 0.86]);
    const alto = Math.max(1, ...lajes.map((l) => l.k)), xs = [...new Set(lajes.map((l) => l.x))].sort((a, b) => a - b);
    const atraso = (x, k) => (xs.indexOf(x) / Math.max(1, xs.length)) * 0.18 + (k / alto) * 0.22;
    const lajeDe = (b) => lajes.reduce((m, l) => (Math.abs(l.x - b.dados.x) + Math.abs(l.y - b.y) * 3 < Math.abs(m.x - b.dados.x) + Math.abs(m.y - b.y) * 3 ? l : m), lajes[0]);
    const onde = new Map([...blocos.values()].map((b) => [b, lajeDe(b)]));
    avisados = new Set(fora());
    P.controles.enabled = false;
    P.animar(1300, (t) => {  // os pisos descem em ordem, os equipamentos pousam neles e os nomes dos problemas sobem por último
      P.posicionar(1 + 0.12 * (1 - saida(trecho(t, 0, 0.85))));
      for (const l of lajes) { const a = atraso(l.x, l.k), k = saida(trecho(t, a, a + 0.45)); l.o.position.y = l.y + 0.7 * (l.k + 0.3) * (1 - k); if (l.t) l.t.alfa = k; }
      for (const [b, l] of onde) {
        const a = atraso(l.x, l.k) + 0.14, k = saida(trecho(t, a, a + 0.4)); b.o.position.y = b.y + (l.o.position.y - l.y) + 0.5 * (1 - k); b.o.visible = k > 0.02;
        if (b.marca) { const q = saida(trecho(t, 0.68, 1)); b.marca.haste.scale.y = Math.max(0.01, b.marca.alto * q); b.marca.t.alfa = trecho(t, 0.8, 1); }
      }
    }, () => { P.controles.enabled = true; chamar(fora()); });
    P.desenhar();
  }

  // Passar o mouse: dica com o estado e destaque da linha; clicar: vai para a linha na lista
  const raio = new THREE.Raycaster(), mouse = new THREE.Vector2();
  function acertar(ev) {
    const r = canvas.getBoundingClientRect();
    mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    raio.setFromCamera(mouse, P.camera);
    const hit = raio.intersectObjects([...blocos.values()].map((b) => b.o), true)[0];
    let o = hit?.object;
    while (o && !o.userData.name) o = o.parent;
    return o ? { d: o.userData, x: ev.clientX - r.left, y: ev.clientY - r.top } : null;
  }
  function textoDica(d) {
    const av = d.availability == null ? "" : `, ${d.availability.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}% no período`;
    return `${d.name}: ${d.maintenance ? "em manutenção" : ROTULO[d.status] || d.status}${av}`;
  }
  function realcar(nome) {
    for (const [n, b] of blocos) b.corpo.emissive.setHex(n === nome ? 0x333333 : 0x000000);
    alvo = nome; P.desenhar();
  }
  const mover = (ev) => {
    const h = acertar(ev), nome = h?.d.name || null;
    if (nome !== alvo) { realcar(nome); aoPassar(nome); }
    canvas.style.cursor = nome ? "pointer" : "";
    if (!h) { dica.hidden = true; return; }
    dica.textContent = textoDica(h.d);
    dica.style.transform = `translate(${h.x + 12}px, ${h.y + 12}px)`;
    dica.hidden = false;
  };
  const sair = () => { dica.hidden = true; if (alvo) { realcar(null); aoPassar(null); } };
  const clicar = (ev) => { const h = acertar(ev); if (h) aoEscolher(h.d.name); };
  canvas.addEventListener("pointermove", mover);
  canvas.addEventListener("pointerleave", sair);
  canvas.addEventListener("click", clicar);

  comecar();

  return {
    atualizar(m) {  // a cada 30 s: refaz a cena sem repetir a entrada nem mexer na câmera
      const pos = P.camera.position.clone(), tgt = P.controles.target.clone();
      mapa = m; construir(m); P.enquadrar([0.92, 0.86]); P.camera.position.copy(pos); P.controles.target.copy(tgt); P.controles.update();
      const agora = fora(), novos = agora.filter((n) => !avisados.has(n));
      avisados = new Set(agora);
      const atual = alvo && blocos.get(alvo);
      if (atual) { realcar(alvo); aoPassar(alvo); if (!dica.hidden) dica.textContent = textoDica(atual.dados); }  // a lista foi refeita: realça a linha de novo
      else { dica.hidden = true; if (alvo) { alvo = null; aoPassar(null); } }
      chamar(novos); P.desenhar();
    },
    destacar(nome) { realcar(nome); },
    destroy() {
      canvas.removeEventListener("pointermove", mover); canvas.removeEventListener("pointerleave", sair); canvas.removeEventListener("click", clicar);
      P.destruir(); daVez.forEach((x) => x.dispose()); fixas.forEach((x) => x.dispose());
      container.replaceChildren();
    },
  };
}
