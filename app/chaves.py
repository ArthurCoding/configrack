"""Gera o conteúdo do .env para o modo de entrega (um container, banco SQLite no volume /dados).

Uso (pacote de entrega):  docker run --rm netconfig-pro:<versão> python -m app.chaves > .env
Cada execução gera chaves novas. Gere UMA vez por instalação e guarde o .env: trocar o TOTP_ENC_KEY
invalida os autenticadores já cadastrados, e trocar o JWT_SECRET derruba as sessões abertas.
"""
import secrets

from cryptography.fernet import Fernet


def main() -> None:
    print("# ConfigRack: chaves desta instalação. Não compartilhe nem envie este arquivo.")
    print("DATABASE_URL=sqlite:////dados/netconfig.db")
    print(f"JWT_SECRET={secrets.token_urlsafe(48)}")
    print(f"TOTP_ENC_KEY={Fernet.generate_key().decode()}")
    print("# false porque o acesso é http://127.0.0.1:8000 na própria máquina. Atrás de proxy com HTTPS, use true.")
    print("COOKIE_SECURE=false")
    print("MONITOR=off")


if __name__ == "__main__":
    main()
