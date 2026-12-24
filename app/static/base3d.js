// Peças comuns às duas vistas 3D (view3d.js e painel3d.js): luz, sombra, etiquetas em HTML, enquadramento e o laço de desenho.
// O laço só existe enquanto algo se move; parado, a cena não gasta processador.
import * as THREE from "./vendor/three/three.module.min.js";
import { OrbitControls } from "./vendor/three/addons/controls/OrbitControls.js";

export const saida = (t) => (t >= 1 ? 1 : t <= 0 ? 0 : 1 - Math.pow(1 - t, 4));  // chega rápido, assenta devagar
export const trecho = (t, a, b) => Math.min(1, Math.max(0, (t - a) / (b - a)));

export function abrirPalco(container, { classe, altura, rotulo, dir, alvoY = 0 }) {
  const canvas = document.createElement("canvas");
  canvas.className = classe;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", rotulo);
  let renderer;
  try { renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }); }
  catch { return null; }  // sem WebGL: quem chamou mostra o aviso e segue sem 3D
  const camada = document.createElement("div");  // texto em HTML por cima do canvas: nítido em qualquer tela
  camada.className = "palco3d-camada";
  const palco = document.createElement("div");
  palco.className = "palco3d";
  palco.append(canvas, camada);

  let largura = container.clientWidth || 800;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(largura, altura);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(30, largura / altura, 0.1, 400);
  scene.add(new THREE.HemisphereLight(0xffffff, 0xb9bec4, 1.9));
  const sol = new THREE.DirectionalLight(0xffffff, 1.75);
  sol.castShadow = true;
  sol.shadow.mapSize.set(2048, 2048);
  sol.shadow.radius = 5; sol.shadow.bias = -0.0004; sol.shadow.normalBias = 0.02;
  scene.add(sol, sol.target);
  const grupo = new THREE.Group();
  scene.add(grupo);

  // Chão invisível que só recebe a sombra
  const chaoGeo = new THREE.PlaneGeometry(400, 400), chaoMat = new THREE.ShadowMaterial({ opacity: 0.2 });
  const chao = new THREE.Mesh(chaoGeo, chaoMat);
  chao.rotation.x = -Math.PI / 2; chao.receiveShadow = true;
  scene.add(chao);

  let etiquetas = [];
  function etiqueta(texto, cls, pos, ancora = "-50%, -100%") {
    const el = document.createElement("span");
    el.className = cls; el.textContent = texto;
    camada.append(el);
    const e = { el, pos, ancora, alfa: 1 };
    etiquetas.push(e);
    return e;
  }
  const limparEtiquetas = () => { etiquetas.forEach((e) => e.el.remove()); etiquetas = []; };

  const controles = new OrbitControls(camera, canvas);
  controles.maxPolarAngle = Math.PI * 0.47;  // a câmera não vai para baixo do chão
  controles.minDistance = 3;

  // Aproxima a câmera até a caixa da cena preencher o quadro, olhando sempre da mesma direção
  const caixa = new THREE.Box3(), centro = new THREE.Vector3(), tam = new THREE.Vector3(), p = new THREE.Vector3(), DIR = new THREE.Vector3(...dir).normalize();
  const vista = new THREE.Vector3(), alvo = new THREE.Vector3();
  function enquadrar(margem = [0.86, 0.8]) {
    const pos = camera.position.clone(), quat = camera.quaternion.clone();
    caixa.setFromObject(grupo); caixa.getCenter(centro); caixa.getSize(tam);
    alvo.copy(centro); alvo.y += alvoY;
    const cantos = [];
    for (const x of [caixa.min.x, caixa.max.x]) for (const y of [caixa.min.y, caixa.max.y]) for (const z of [caixa.min.z, caixa.max.z]) cantos.push(new THREE.Vector3(x, y, z));
    const cabe = (d) => {
      camera.position.copy(alvo).addScaledVector(DIR, d); camera.lookAt(alvo); camera.updateMatrixWorld(true);
      return cantos.every((c) => { p.copy(c).project(camera); return p.z < 1 && Math.abs(p.x) <= margem[0] && Math.abs(p.y) <= margem[1]; });
    };
    let a = 1, b = 400;
    camera.far = 4000; camera.updateProjectionMatrix();
    for (let i = 0; i < 24; i++) { const m = (a + b) / 2; if (cabe(m)) b = m; else a = m; }
    vista.copy(alvo).addScaledVector(DIR, b);
    controles.maxDistance = Math.max(40, b * 2.2);
    camera.far = controles.maxDistance + tam.length() * 2 + 10; camera.updateProjectionMatrix();
    camera.position.copy(pos); camera.quaternion.copy(quat);
    // A luz acompanha o tamanho da cena, senão a sombra perde nitidez ou some
    const r = Math.max(4, tam.length() * 0.6), c = sol.shadow.camera;
    sol.position.copy(centro).add(p.set(-0.45 * r, 1.5 * r, 0.9 * r)); sol.target.position.copy(centro);
    c.left = c.bottom = -r; c.right = c.top = r; c.near = 0.1; c.far = r * 5; c.updateProjectionMatrix();
    chao.position.y = caixa.min.y - 0.002;
  }
  function posicionar(longe = 1) {  // longe > 1: começa mais afastado, na mesma direção
    camera.position.copy(alvo).addScaledVector(DIR, vista.distanceTo(alvo) * longe);
    controles.target.copy(alvo); controles.update();
  }

  function desenhar() {
    renderer.render(scene, camera);
    const w = canvas.clientWidth, hgt = canvas.clientHeight;
    for (const e of etiquetas) {
      p.copy(e.pos).project(camera);
      const fora = p.z > 1 || Math.abs(p.x) > 1.05 || Math.abs(p.y) > 1.05;
      e.el.hidden = fora;
      if (!fora) { e.el.style.transform = `translate(${((p.x + 1) / 2) * w}px, ${((1 - p.y) / 2) * hgt}px) translate(${e.ancora})`; e.el.style.opacity = e.alfa; }
    }
  }

  // Animações: cada uma recebe 0..1 e some ao terminar. Pausa fora da tela ou com a aba oculta.
  let quadro = 0, naTela = true, aba = !document.hidden;
  const anims = new Set();
  function laco(agora) {
    quadro = 0;
    for (const a of anims) {
      a.t0 ??= agora;
      const k = Math.min(1, (agora - a.t0) / a.dur);
      a.fn(k);
      if (k >= 1) { anims.delete(a); a.fim?.(); }
    }
    desenhar();
    pedir();
  }
  const pedir = () => { if (!quadro && anims.size && naTela && aba) quadro = requestAnimationFrame(laco); };
  const calmo = !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  function animar(dur, fn, fim) {
    if (calmo) { fn(1); fim?.(); desenhar(); return null; }
    const a = { dur, fn, fim };
    fn(0); anims.add(a); pedir();
    return a;
  }
  const parar = (a) => { if (a) anims.delete(a); };
  controles.addEventListener("change", () => { if (!quadro) desenhar(); });

  const io = new IntersectionObserver(([e]) => { naTela = e.isIntersecting; pedir(); });
  io.observe(canvas);
  const aoOcultar = () => { aba = !document.hidden; pedir(); };
  document.addEventListener("visibilitychange", aoOcultar);
  const ro = new ResizeObserver(() => {
    const w = palco.clientWidth;
    if (!w || w === largura) return;
    largura = w; renderer.setSize(w, altura); camera.aspect = w / altura; camera.updateProjectionMatrix(); if (!quadro) desenhar();
  });
  ro.observe(palco);

  return {
    THREE, canvas, camada, palco, scene, camera, controles, grupo, calmo, vista, alvo,
    etiqueta, limparEtiquetas, enquadrar, posicionar, desenhar, animar, parar,
    destruir() {
      if (quadro) cancelAnimationFrame(quadro);
      anims.clear(); io.disconnect(); ro.disconnect(); document.removeEventListener("visibilitychange", aoOcultar);
      limparEtiquetas(); controles.dispose(); chaoGeo.dispose(); chaoMat.dispose(); sol.dispose(); renderer.dispose(); renderer.forceContextLoss();
    },
  };
}

// Caixa com cantos arredondados (o chanfro pega a luz e tira a cara de cubo)
export function caixaMacia(w, h, d, r = 0.05) {
  const x = w / 2 - r, y = h / 2 - r, f = new THREE.Shape();
  f.moveTo(-x, -h / 2); f.lineTo(x, -h / 2); f.quadraticCurveTo(w / 2, -h / 2, w / 2, -y); f.lineTo(w / 2, y); f.quadraticCurveTo(w / 2, h / 2, x, h / 2);
  f.lineTo(-x, h / 2); f.quadraticCurveTo(-w / 2, h / 2, -w / 2, y); f.lineTo(-w / 2, -y); f.quadraticCurveTo(-w / 2, -h / 2, -x, -h / 2);
  const b = Math.min(r, d / 4) * 0.6, g = new THREE.ExtrudeGeometry(f, { depth: d - 2 * b, bevelEnabled: true, bevelThickness: b, bevelSize: b, bevelOffset: -b, bevelSegments: 2, curveSegments: 5 });
  g.translate(0, 0, -(d - 2 * b) / 2);
  return g;
}
