#!/usr/bin/env python
"""ConfigRack — Inicialização local (SQLite, modo desenvolvimento).

Uso:
    python scripts/iniciar.py

Na primeira execução:
  1. Gera .env com chaves aleatórias (JWT_SECRET, TOTP_ENC_KEY)
  2. Cria banco SQLite (configrack.db)
  3. Pede senha do admin (mín. 12 chars)
  4. Mostra QR code + chave TOTP para cadastrar no autenticador
  5. Sobe o servidor em http://127.0.0.1:8000/

Nas próximas execuções: apenas sobe o servidor (usa .env e banco existentes).

Para produção: use deploy/nginx.conf + docker-compose.yml + PostgreSQL.
"""
import getpass
import os
import secrets
import sys
from pathlib import Path

AQUI = Path(__file__).parent.parent
ENV = AQUI / ".env"
DB_FILE = AQUI / "configrack.db"


def preparar_env():
    """Cria .env com secrets se não existir."""
    if ENV.exists():
        return False  # já existe

    from cryptography.fernet import Fernet

    ENV.write_text(
        f"DATABASE_URL=sqlite:///{DB_FILE.as_posix()}\n"
        f"JWT_SECRET={secrets.token_urlsafe(48)}\n"
        f"TOTP_ENC_KEY={Fernet.generate_key().decode()}\n"
        "COOKIE_SECURE=false\n"
        "MONITOR=on\n",
        encoding="utf-8",
    )
    try:
        ENV.chmod(0o600)
    except OSError:
        pass
    print(f"[+] Arquivo .env criado em {ENV}")
    return True


def carregar_env():
    """Carrega variáveis do .env para os.environ."""
    for linha in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in linha and not linha.startswith("#"):
            k, _, v = linha.partition("=")
            os.environ.setdefault(k.strip(), v.strip())


def gerar_qr_code_totp(secret: str, username: str = "admin", issuer: str = "ConfigRack") -> str:
    """Gera QR code ASCII do TOTP para terminal (compatível com Windows)."""
    import pyotp
    import qrcode

    uri = pyotp.totp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=1,
        border=1,
    )
    qr.add_data(uri)
    qr.make(fit=True)
    # Renderiza matriz como ASCII puro (funciona no Windows terminal - usa apenas # e espaço)
    matrix = qr.get_matrix()
    lines = []
    for row in matrix:
        lines.append(''.join('##' if cell else '  ' for cell in row))
    return '\n'.join(lines)


def main():
    primeira_vez = preparar_env()
    carregar_env()

    sys.path.insert(0, str(AQUI))

    # Falha cedo se deps não instaladas
    import pyotp  # noqa: F401
    import qrcode  # noqa: F401
    from sqlalchemy import select

    from app.auth import create_user
    from app.db import Session, User, init_db

    init_db()

    with Session() as s:
        if not s.scalar(select(User).limit(1)):
            print("\n" + "=" * 60)
            print("  PRIMEIRA EXECUÇÃO — CRIAR ADMINISTRADOR")
            print("=" * 60)

            while True:
                senha = getpass.getpass("Senha do admin (mín. 12 caracteres): ")
                if senha != getpass.getpass("Confirme a senha: "):
                    print("  [x] Senhas não conferem. Tente novamente.\n")
                    continue
                try:
                    segredo_totp = create_user(s, "admin", senha, "admin", mfa=True)
                    break
                except ValueError as e:
                    print(f"  [x] {e}\n")
                    continue

            # Gera e mostra QR code
            qr_ascii = gerar_qr_code_totp(segredo_totp)
            print("\n" + "=" * 60)
            print("  CONFIGURE SEU AUTENTICADOR (Google/Microsoft Authenticator,")
            print("  Authy, 1Password, Bitwarden, etc.)")
            print("=" * 60)
            print(qr_ascii)
            print(f"  Chave secreta (base32): {segredo_totp}")
            print("=" * 60)
            print("  [i] Escaneie o QR code OU digite a chave manualmente.")
            print("  [i] A chave NÃO será mostrada novamente.")
            print("=" * 60)

            try:
                input("\nPressione Enter depois de cadastrar no autenticador... ")
            except KeyboardInterrupt:
                print("\n\nCancelado.")
                return

    import uvicorn

    print("\n" + "=" * 60)
    print("  ConfigRack rodando em: http://127.0.0.1:8000/")
    print("  Ctrl+C para parar")
    print("=" * 60 + "\n")

    try:
        uvicorn.run("app.main:app", host="127.0.0.1", port=8000, log_level="warning")
    except KeyboardInterrupt:
        print("\n\nEncerrado.")


if __name__ == "__main__":
    main()