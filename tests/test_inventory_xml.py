"""Verifica a importação no DOM real do Chrome disponível nos runners Ubuntu."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_offline_nmap_report(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium-browser")
    if not chrome:
        pytest.skip("Chrome não instalado")
    shutil.copy(Path(__file__).resolve().parents[1] / "app/static/app.js", tmp_path / "app.js")
    page = tmp_path / "test.html"
    page.write_text("""<!doctype html><meta charset="utf-8"><div id="app"></div>
<script>window.fetch = () => new Promise(() => {});</script><script src="app.js"></script><script>
const xml = '<!DOCTYPE nmaprun><nmaprun><host><address addrtype="ipv4" addr="192.0.2.1"/><ports>' +
  '<port protocol="tcp" portid="443"><state state="open"/><service name="https"/></port>' +
  '<port protocol="tcp" portid="80"><state state="closed"/></port></ports></host>' +
  '<host><address addrtype="ipv4" addr="192.0.2.2"/></host></nmaprun>';
const rows = observedServices(xml, "192.0.2.1");
function rejected(input) {
  try { observedServices(input, "192.0.2.1"); return false; } catch { return true; }
}
if (rows.length === 1 && rows[0].service === "https" && rows[0].port === "443" &&
    observedServices(xml, "192.0.2.2").length === 0 && rejected("<nmaprun/>") && rejected("<broken>") &&
    rejected('<!DOCTYPE nmaprun SYSTEM "invalid"><nmaprun/>')) {
  document.body.dataset.result = "passed";
}
</script>""", encoding="utf-8")
    run = subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu",
                          "--user-data-dir=" + str(tmp_path / "profile"), "--dump-dom", page.as_uri()],
                         capture_output=True, text=True, timeout=30, check=True)
    assert '<body data-result="passed">' in run.stdout
