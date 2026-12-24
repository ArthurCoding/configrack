"""Fala com o console serial do MikroTik CHR (QEMU -serial tcp) sem bibliotecas extras.

    python lab/ci/console.py primeiro-login <senha>        # admin sem senha -> recusa a licença -> define a senha
    python lab/ci/console.py comando <senha> "<comando>"   # entra (se preciso) e roda um comando, imprime a saída

A VM é descartável e só existe durante o job; a senha é gerada no próprio job.
"""
import re
import socket
import sys
import time

HOST, PORT = "127.0.0.1", 4555
PROMPT = re.compile(rb"\] > $|\] >\s*$")


class Console:
    def __init__(self):
        for _ in range(120):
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

    def expect(self, padroes, timeout=60):
        fim = time.time() + timeout
        while time.time() < fim:
            for i, p in enumerate(padroes):
                m = re.search(p, self.buf)
                if m:
                    antes, self.buf = self.buf[:m.end()], self.buf[m.end():]
                    return i, antes
            self.s.settimeout(max(0.1, fim - time.time()))
            try:
                pedaco = self.s.recv(65536)
            except socket.timeout:
                break
            if not pedaco:
                break
            self.buf += pedaco
        raise TimeoutError(f"esperava {padroes!r}; último texto: {self.buf[-400:]!r}")


def limpar(texto: bytes) -> str:
    return re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]", b"", texto).decode(errors="replace").replace("\r", "")


def entrar(c: Console, senha: str, primeiro: bool):
    c.send("")
    i, _ = c.expect([rb"Login: ?$", PROMPT], timeout=300)
    if i == 1:
        return
    c.send("admin")
    c.expect([rb"Password: ?$"])
    c.send("" if primeiro else senha)
    while True:
        i, _ = c.expect([rb"license\? \[Y/n\]:? ?", rb"new password>? ?$", rb"repeat new password>? ?$", PROMPT,
                         rb"Login failed"], timeout=60)
        if i == 0:
            c.send("n")
        elif i in (1, 2):
            c.send(senha)
        elif i == 3:
            return
        else:
            sys.exit("login recusado no console")


def main():
    acao, senha = sys.argv[1], sys.argv[2]
    c = Console()
    entrar(c, senha, primeiro=acao == "primeiro-login")
    if acao == "comando":
        cmd = sys.argv[3]
        c.send(cmd + " without-paging" if " print" in cmd else cmd)  # sem paginação no console serial
        _, saida = c.expect([PROMPT], timeout=int(sys.argv[4]) if len(sys.argv) > 4 else 120)
        print(limpar(saida))


if __name__ == "__main__":
    main()
