"""Cria usuário: python -m app.cli <usuario> <viewer|operator|admin> [--no-mfa]

A senha é pedida no terminal (nunca por argumento, para não ficar no histórico do shell).
O segredo TOTP aparece UMA vez, aqui: cadastre no app autenticador na hora.
"""
import getpass
import sys

import pyotp

from .auth import create_user
from .db import Session, init_db


def main():
    args = [a for a in sys.argv[1:] if a != "--no-mfa"]
    if len(args) != 2:
        sys.exit(__doc__)
    username, role = args
    pw = getpass.getpass("Senha (mín. 12 caracteres): ")
    if pw != getpass.getpass("Repita a senha: "):
        sys.exit("As senhas não conferem.")
    init_db()
    try:
        with Session() as s:
            secret = create_user(s, username, pw, role, mfa="--no-mfa" not in sys.argv)
    except ValueError as e:
        sys.exit(str(e))
    if secret:
        print("Cadastre no autenticador:", pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="ConfigRack"))
    print("Usuário criado.")


if __name__ == "__main__":
    main()
