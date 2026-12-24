"""Pacote de entrega: chaves geradas e regras de segurança do container que não podem regredir."""
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

RAIZ = Path(__file__).resolve().parent.parent


def _env(texto):
    return dict(l.split("=", 1) for l in texto.splitlines() if l and not l.startswith("#"))


def test_chaves_gera_env_completo_e_diferente_a_cada_vez():
    rodar = lambda: subprocess.run([sys.executable, "-m", "app.chaves"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout
    a, b = _env(rodar()), _env(rodar())
    assert a["DATABASE_URL"] == "sqlite:////dados/configrack.db"
    assert len(a["JWT_SECRET"]) >= 48 and a["JWT_SECRET"] != b["JWT_SECRET"]
    Fernet(a["TOTP_ENC_KEY"].encode())  # chave válida
    assert a["TOTP_ENC_KEY"] != b["TOTP_ENC_KEY"]
    assert a["COOKIE_SECURE"] == "false" and a["MONITOR"] == "off"


def test_container_sem_root_e_publicado_so_no_localhost():
    dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "\nUSER configrack\n" in dockerfile and "HEALTHCHECK" in dockerfile
    compose = (RAIZ / "entrega" / "compose.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8000:8000"' in compose
    assert "read_only: true" in compose and "cap_drop: [ALL]" in compose and "no-new-privileges:true" in compose


def test_cabecalho_do_proxy_so_e_aceito_de_quem_foi_configurado():
    dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "FORWARDED_ALLOW_IPS=127.0.0.1" in dockerfile and "--forwarded-allow-ips" not in dockerfile
    compose = (RAIZ / "entrega" / "compose.yml").read_text(encoding="utf-8")
    ativas = [l for l in compose.splitlines() if "FORWARDED_ALLOW_IPS" in l and not l.lstrip().startswith("#")]
    assert ativas == []  # no padrão (só localhost) o compose não confia em ninguém; o LEIA-ME explica quando ligar


def test_dockerignore_nao_deixa_segredo_entrar_na_imagem():
    ignorados = (RAIZ / ".dockerignore").read_text(encoding="utf-8").split()
    for item in (".env", ".env.*", "*.db", ".git"):
        assert item in ignorados
