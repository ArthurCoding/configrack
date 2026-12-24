"""Backup e restauração do banco SQLite do modo de entrega (volume /dados).

    python -m app.backup salvar                 -> grava /dados/backup-AAAAMMDD-HHMMSS.db (pode ser com o app rodando)
    python -m app.backup restaurar <arquivo.db> -> substitui o banco atual pelo arquivo (SÓ com o app parado)
    python -m app.backup restaurar <arquivo.db> --banco-atual-danificado
                                                -> idem, quando o banco atual nem abre (exige JWT_SECRET novo)

salvar usa a API de backup do SQLite: a cópia é consistente mesmo com gravações em andamento.

restaurar exige o app parado (no Docker: `docker compose stop app` e depois `docker compose run --rm app python -m
app.backup restaurar ...`), porque nada pode gravar no banco entre a cópia de segurança e a troca. Ela:
1. recusa o próprio banco ativo como origem e arquivos que não tenham o esquema do ConfigRack;
2. prepara tudo numa cópia temporária, ao lado do banco: derruba as sessões (token_version de todos passa a ser maior
   que qualquer valor já usado no banco atual, então nenhuma sessão anterior, revogada ou não, volta a valer, nem
   repetindo a mesma restauração) e grava "backup_restaurado" na trilha de auditoria da própria cópia;
3. guarda o banco atual em antes-de-restaurar-*.db e só então troca os arquivos de uma vez (os.replace).
Só para SQLite. Em PostgreSQL use pg_dump/pg_restore.
"""
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

COLUNAS_OBRIGATORIAS = {"users": {"username", "token_version", "password_hash", "role"},
                        "audit_log": {"ts", "event", "username", "ip", "detail"}}


def _caminho_do_banco() -> Path:
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("sqlite:///"):
        sys.exit("Backup por este comando só funciona com SQLite. Em PostgreSQL use pg_dump.")
    return Path(url.removeprefix("sqlite:///"))


def _so_leitura(caminho: Path) -> sqlite3.Connection:
    # URI codificada (nomes com % ou espaço funcionam) e mode=ro (origem inexistente não vira banco vazio)
    return sqlite3.connect(caminho.resolve().as_uri() + "?mode=ro", uri=True)


def _reservar(pasta: Path, prefixo: str) -> Path:
    """Cria o arquivo de destino de forma exclusiva: duas execuções simultâneas nunca recebem o mesmo nome."""
    base, n = f"{prefixo}-{datetime.now():%Y%m%d-%H%M%S}", 1
    while True:
        destino = pasta / (f"{base}.db" if n == 1 else f"{base}-{n}.db")
        try:
            with open(destino, "x"):
                return destino
        except FileExistsError:
            n += 1


def _copiar(origem: Path, destino: Path) -> None:
    with _so_leitura(origem) as src, sqlite3.connect(destino) as dst:
        src.backup(dst)


def salvar(banco: Path, pasta: Path | None = None, prefixo: str = "backup") -> Path:
    destino = _reservar(pasta or banco.parent, prefixo)
    _copiar(banco, destino)
    return destino


def _conferir_esquema(c: sqlite3.Connection, nome: str) -> None:
    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        sys.exit(f"{nome} está corrompido; nada foi alterado.")
    for tabela, colunas in COLUNAS_OBRIGATORIAS.items():
        tem = {linha[1] for linha in c.execute(f"PRAGMA table_info({tabela})")}
        if not colunas <= tem:
            sys.exit(f"{nome} não tem o esquema esperado do ConfigRack (tabela {tabela}: falta "
                     f"{', '.join(sorted(colunas - tem))}). Abra-o uma vez numa instalação do app para atualizar o "
                     "esquema, faça backup dele e restaure esse backup. Nada foi alterado.")


def _exportar(evento: dict) -> None:
    """Manda o evento também para o arquivo/syslog de auditoria configurado (AUDIT_LOG_FILE, AUDIT_SYSLOG)."""
    from .audit import export  # import tardio: só aqui o app precisa do ambiente completo
    if export.handlers:
        export.info(json.dumps(evento, ensure_ascii=False))


def restaurar(banco: Path, arquivo: Path, atual_danificado: bool = False) -> Path | None:
    if not arquivo.exists():
        sys.exit(f"{arquivo} não existe; nada foi alterado.")
    if banco.exists() and arquivo.samefile(banco):
        sys.exit("A origem é o próprio banco ativo; nada foi alterado.")
    with _so_leitura(arquivo) as c:
        _conferir_esquema(c, arquivo.name)

    trava = banco.parent / ".restaurar.lock"
    try:
        trava.open("x").close()  # duas restaurações no mesmo volume nunca correm juntas
    except FileExistsError:
        sys.exit(f"Outra restauração está em andamento. Se uma anterior foi interrompida, apague {trava} e repita.")
    temporario = None
    try:
        maior_atual = None
        if banco.exists():
            try:
                with _so_leitura(banco) as c:
                    maior_atual = c.execute("SELECT COALESCE(MAX(token_version), 0) FROM users").fetchone()[0] or 0
            except sqlite3.DatabaseError as e:
                if not atual_danificado:
                    sys.exit(f"O banco atual não abre ({e}). Troque o JWT_SECRET do .env e repita com "
                             "--banco-atual-danificado: ele guarda o arquivo danificado como está. Nada foi alterado.")
        else:
            maior_atual = 0
        # Banco atual ilegível: não dá para saber a maior versão emitida; usa o relógio (cresce a cada restauração)
        salto = (maior_atual + 1) if maior_atual is not None else int(time.time())

        temporario = _reservar(banco.parent, ".restaurando")
        _copiar(arquivo, temporario)
        ts = datetime.now(timezone.utc)
        detalhe = f"origem={arquivo.name}" + ("" if maior_atual is not None else " atual=danificado")
        with sqlite3.connect(temporario) as c:
            # Toda versão nova fica acima de qualquer uma emitida no banco atual: sessão anterior não volta a valer.
            c.execute("UPDATE users SET token_version = token_version + ?", (salto,))
            c.execute("INSERT INTO audit_log (ts, event, username, ip, detail) VALUES (?, ?, ?, ?, ?)",
                      (ts.replace(tzinfo=None).isoformat(sep=" "), "backup_restaurado", None, "cli", detalhe[:200]))
        seguro = None
        if banco.exists():
            if maior_atual is not None:
                seguro = salvar(banco, banco.parent, "antes-de-restaurar")
            else:  # ilegível para o SQLite: guarda os bytes como estão
                seguro = _reservar(banco.parent, "antes-de-restaurar-danificado")
                shutil.copyfile(banco, seguro)
        os.replace(temporario, banco)  # troca atômica: ou fica o banco antigo inteiro, ou o restaurado inteiro
        temporario = None
    finally:
        if temporario is not None:
            temporario.unlink(missing_ok=True)
        trava.unlink(missing_ok=True)
    _exportar({"ts": ts.isoformat(), "event": "backup_restaurado", "username": None, "ip": "cli", "detail": detalhe})
    return seguro


def main() -> None:
    args = sys.argv[1:]
    banco = _caminho_do_banco()
    if args == ["salvar"]:
        print(salvar(banco))
    elif len(args) in (2, 3) and args[0] == "restaurar" and args[2:] in ([], ["--banco-atual-danificado"]):
        seguro = restaurar(banco, Path(args[1]), atual_danificado=len(args) == 3)
        print(f"Restaurado. O banco anterior ficou em {seguro}. Suba o app e entre de novo (as sessões caíram).")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
