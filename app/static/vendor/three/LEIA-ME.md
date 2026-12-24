# Three.js vendorizado

- Versão: three@0.187.0 (npm), baixado de cdn.jsdelivr.net em 28/11/2026. Licença MIT.
- `three.module.min.js` = build/three.module.min.js
- `three.core.js` = build/three.core.min.js renomeado (o módulo importa "./three.core.js")
- `addons/controls/OrbitControls.js` = examples/jsm/controls/OrbitControls.js, com UMA alteração:
  linha 12 `from 'three'` trocada por `from '../../three.module.min.js'`, porque a CSP (`script-src 'self'`)
  bloqueia importmap inline.

Para atualizar: baixar a nova versão dos mesmos caminhos, repetir o renome e a troca da linha.
