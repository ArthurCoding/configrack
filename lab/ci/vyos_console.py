"""Fala com o console serial do VyOS (QEMU -serial tcp) sem bibliotecas extras.

    python lab/ci/vyos_console.py instalar <senha-live> <senha-nova>   # live -> install image (disco virtio)
    python lab/ci/vyos_console.py comando <senha> "<comando>" [timeout]  # modo operacional, imprime a saída
    python lab/ci/vyos_console.py configurar <senha> <arquivo>          # modo de configuração, linha por linha
    python lab/ci/vyos_console.py reiniciar <senha>                     # reboot now

A VM é descartável e só existe durante o job; as senhas são geradas no próprio job.
"""
import re
import socket
import sys
import time

HOST, PORT = "127.0.0.1", 4556
OP = rb"@[\w.-]+:~\$ ?$"        # vyos@vyos:~$
CFG = rb"@[\w.-]+# ?$"          # vyos@vyos#
LOGIN = rb"login: ?$"
SENHA = rb"Password: ?$"


class Console:
    def __init__(self):
        for _ in range(150):
            try:
                self.s = socket.create_connection((HOST, PORT), timeout=5)
                break
            except OSError:
                time.sleep(2)
        else:
            sys.exit("console serial não abriu")
        self.buf = b""

    def send(self, text: str):
        self.s.sendall(text.encode() + b"\r")

    def drenar(self, quieto=0.7):
        """Descarta o que já chegou (prompts repetidos) para a próxima resposta começar limpa."""
        self.buf = b""
        while True:
            self.s.settimeout(quieto)
            try:
                if not self.s.recv(65536):
                    return
            except socket.timeout:
                return

    def expect(self, padroes, timeout=60):
        fim = time.time() + timeout
        while time.time() < fim:
            limpo = limpar_b(self.buf)
            for i, p in enumerate(padroes):
                m = re.search(p, limpo)
                if m:
                    antes, self.buf = limpo[:m.end()], b""
                    return i, antes
            self.s.settimeout(max(0.1, min(5, fim - time.time())))
            try:
                pedaco = self.s.recv(65536)
            except socket.timeout:
                continue
            if not pedaco:
                break
            self.buf += pedaco
        raise TimeoutError(f"esperava {padroes!r}; último texto: {limpar_b(self.buf)[-600:]!r}")


def limpar_b(texto: bytes) -> bytes:
    return re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b[=>]|\r", b"", texto)


def limpar(texto: bytes) -> str:
    return texto.decode(errors="replace")


def entrar(c: Console, senha: str, timeout=1500):
    """Do ponto em que estiver (boot, login, shell) até o prompt operacional."""
    c.send("")
    tentativas = 0
    while True:
        i, _ = c.expect([LOGIN, SENHA, OP, CFG], timeout=timeout)
        if i == 0:
            tentativas += 1
            if tentativas > 4:
                sys.exit("login recusado no console do VyOS")
            c.send("vyos")
        elif i == 1:
            c.send(senha)
        elif i == 2:
            return
        else:
            c.send("exit discard")


def operar(c: Console, cmd: str, timeout=120) -> str:
    c.drenar()
    c.send(cmd)
    _, saida = c.expect([OP], timeout=timeout)
    return limpar(saida)


def instalar(c: Console, senha_live: str, senha: str):
    entrar(c, senha_live)
    c.send("install image")
    respostas = [
        (rb"\[y/N\]:? ?$", "y"),
        (rb"\[Y/n\]:? ?$", "y"),
        (rb"[Pp]assword[^\n]*:? ?$", senha),
        (rb"(?i)console[^\n]*\(Default: \w\)[^\n]*:? ?$", "S"),
        (rb"\(Default: [^)\n]*\)[^\n]*:? ?$", ""),
        (rb"(?i)installed successfully|please reboot", None),
        (OP, None),
    ]
    vistos = []
    while True:
        i, antes = c.expect([p for p, _ in respostas], timeout=900)
        linha = limpar(antes).strip().splitlines()[-1] if limpar(antes).strip() else ""
        vistos.append(linha)
        print(f"   instalador: {linha!r}", flush=True)
        if respostas[i][1] is None:
            ok = i == 5 or b"successfully" in antes
            if not ok:
                sys.exit("install image terminou sem a mensagem de sucesso:\n" + "\n".join(vistos[-10:]))
            return
        c.send(respostas[i][1])


def configurar(c: Console, senha: str, arquivo: str):
    entrar(c, senha)
    c.send("configure")
    c.expect([CFG])
    erros = []
    for linha in open(arquivo, encoding="utf-8").read().splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        c.drenar(0.3)
        c.send(linha)
        _, saida = c.expect([CFG, OP], timeout=300)
        texto = limpar(saida)
        print(texto.strip().splitlines()[-2] if len(texto.strip().splitlines()) > 1 else texto.strip(), flush=True)
        if re.search(r"(?im)^\s*(Error|Invalid|Set failed|Commit failed|\[\[.*\]\] failed)", texto):
            erros.append(f"{linha}\n{texto.strip()}")
    c.send("exit")
    c.expect([OP, CFG])
    if erros:
        print("\n".join(erros))
        sys.exit("a configuração teve erros (acima)")


def main():
    acao = sys.argv[1]
    c = Console()
    if acao == "instalar":
        instalar(c, sys.argv[2], sys.argv[3])
    elif acao == "comando":
        entrar(c, sys.argv[2])
        operar(c, "set terminal length 0")
        print(operar(c, sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 120))
    elif acao == "configurar":
        configurar(c, sys.argv[2], sys.argv[3])
    elif acao == "reiniciar":
        entrar(c, sys.argv[2])
        c.send("reboot now")
        time.sleep(5)
    else:
        sys.exit(f"ação desconhecida: {acao}")


if __name__ == "__main__":
    main()
