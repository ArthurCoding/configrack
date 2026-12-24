import shutil
import subprocess
from pathlib import Path

import pytest


def test_demo_without_api(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium-browser")
    if not chrome:
        pytest.skip("Chrome não instalado")
    static = Path(__file__).resolve().parents[1] / "app/static"
    shutil.copy(static / "app.js", tmp_path)
    page = tmp_path / "demo.html"
    html = (static / "demo-portas.html").read_text(encoding="utf-8")
    probe = """<script>
let apiCalls = 0;
window.fetch = () => { apiCalls++; return Promise.reject(Error("offline")); };
document.addEventListener("DOMContentLoaded", () => {
  document.querySelector("button").click();
  const down = document.querySelector("#app").textContent.includes("Porta 2 · Ativa → Inativa");
  document.querySelector("button").click();
  const up = document.querySelector("#app").textContent.includes("Porta 2 · Inativa → Ativa");
  document.querySelector("button").click();
  if (down && up && !apiCalls && document.querySelector("#app").textContent.includes("Nenhuma mudança observada.")) {
    document.body.dataset.result = "passed";
  }
});
</script>"""
    page.write_text(html.replace("</head>", probe + "</head>"), encoding="utf-8")
    result = subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu",
                             "--user-data-dir=" + str(tmp_path / "profile"), "--dump-dom", page.as_uri()],
                            capture_output=True, text=True, timeout=30, check=True)
    assert '<body data-result="passed">' in result.stdout
