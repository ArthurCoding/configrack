import copy


BASE = {
    "hostname": "SW-CORE-01",
    "timezone": "America/Fortaleza",
    "admin_user": "netadmin",
    "vlans": [
        {"id": 10, "name": "GERENCIA", "subnet": "192.168.10.0/24", "gateway": "192.168.10.1", "dhcp": True, "is_mgmt": True},
        {"id": 20, "name": "SERVIDORES", "subnet": "192.168.20.0/24", "gateway": "192.168.20.1", "dhcp": True},
        {"id": 30, "name": "WIFI_VISITANTES", "subnet": "192.168.30.0/24", "gateway": "192.168.30.1", "dhcp": True},
    ],
    "ports": [
        {"number": 1, "role": "wan"},
        {"number": 2, "role": "access", "access_vlan": 10},
        {"number": 3, "role": "access", "access_vlan": 20},
        {"number": 4, "role": "access", "access_vlan": 30},
        {"number": 5, "role": "trunk", "trunk_vlans": [10, 20, 30]},
    ],
}


def cfg(**over):
    c = copy.deepcopy(BASE)
    c.update(over)
    return c


def test_valid_config_generates_without_any_password(client):
    r = client.post("/generate/mikrotik", json=BASE)
    assert r.status_code == 200
    s = r.text
    assert "password" not in s.lower() and "MudarSenha" not in s  # pilares 1 e 3
    assert "disabled=yes" in s and s.rstrip().endswith("vlan-filtering=yes")


def test_command_injection_in_text_fields_is_rejected(client):  # pilar 4
    for field, bad in [("hostname", 'x"; /system reset-configuration'), ("admin_user", 'a" ;b'), ("timezone", "UTC; x")]:
        assert client.post("/validate", json=cfg(**{field: bad})).status_code == 422
    v = copy.deepcopy(BASE["vlans"])
    v[0]["name"] = 'X"; /user remove [find]'
    assert client.post("/validate", json=cfg(vlans=v)).status_code == 422


def test_overlapping_subnets_block_generation(client):
    v = copy.deepcopy(BASE["vlans"])
    v[1].update(subnet="192.168.10.128/25", gateway="192.168.10.129", dhcp=False)  # string diferente, rede sobreposta
    r = client.post("/generate/mikrotik", json=cfg(vlans=v))
    assert r.status_code == 422 and "sobrepostas" in str(r.json())


def test_bad_inputs_rejected(client):
    v = copy.deepcopy(BASE["vlans"])
    v[0]["id"] = 5000
    assert client.post("/validate", json=cfg(vlans=v)).status_code == 422
    v = copy.deepcopy(BASE["vlans"])
    v[0]["gateway"] = "10.0.0.1"  # fora da sub-rede
    assert client.post("/validate", json=cfg(vlans=v)).status_code == 422
    assert client.post("/validate", json=cfg(senha="x")).status_code == 422  # campo extra proibido


def test_mgmt_vlan_unassigned_is_lockout_error(client):
    ports = [p for p in copy.deepcopy(BASE["ports"]) if p.get("access_vlan") != 10]  # deepcopy: não vazar mutação para outros testes
    ports[-1]["trunk_vlans"] = [20, 30]
    body = client.post("/validate", json=cfg(ports=ports)).json()
    assert body["ok"] is False and any("lockout" in i["message"] for i in body["issues"])


def test_oversized_body_is_rejected(client):
    big = "x" * (300 * 1024)
    r = client.post("/validate", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413


# --- interface web ---
def test_ui_is_served_with_strict_headers(anon):
    r = anon.get("/")
    assert r.status_code == 200 and "ConfigRack" in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert anon.get("/static/app.js").status_code == 200 and anon.get("/static/style.css").status_code == 200
    assert anon.get("/docs").status_code == 404 and anon.get("/openapi.json").status_code == 404


def test_ui_source_has_no_xss_or_inline_code_patterns():
    from pathlib import Path
    ui = Path(__file__).parent.parent / "app" / "static"
    js = (ui / "app.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "localStorage", "sessionStorage"):
        assert bad not in js, f"padrão proibido na interface: {bad}"
    html = (ui / "index.html").read_text(encoding="utf-8").lower()
    assert "<script>" not in html and " onclick=" not in html and "style=" not in html and "<style" not in html


def test_me_returns_role_only_when_logged_in(client):
    from fastapi.testclient import TestClient

    from app.main import app
    assert TestClient(app).get("/auth/me").status_code == 401  # cliente novo, sem cookie
    assert client.get("/auth/me").json() == {"username": "operador", "role": "operator"}


def test_gateway_inside_dhcp_pool_blocks_generation_and_second_wan_warns(client):
    v = copy.deepcopy(BASE["vlans"])
    v[1]["gateway"] = "192.168.20.150"  # cairia dentro do pool .100-.200
    r = client.post("/generate/vyos", json=cfg(vlans=v))
    assert r.status_code == 422 and "pool DHCP" in str(r.json())
    v[1].update(gateway="192.168.20.150", dhcp=False)  # sem DHCP o endereço é livre
    assert client.post("/generate/vyos", json=cfg(vlans=v)).status_code == 200
    ports = copy.deepcopy(BASE["ports"]) + [{"number": 6, "role": "wan"}]
    body = client.post("/validate", json=cfg(ports=ports)).json()
    assert body["ok"] is True and any("Mais de uma porta WAN" in i["message"] for i in body["issues"])


def test_ui_javascript_parses():
    """Erro de sintaxe no app.js derruba a interface inteira e nenhum teste de API percebe."""
    import shutil
    import subprocess
    from pathlib import Path

    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js não instalado")
    js = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
