"""Backup e restauração do SQLite (app.backup): cópia consistente, restauração validada e sessões antigas derrubadas."""
import sqlite3

import pytest

from app import backup


def _banco(caminho, usuarios):
    with sqlite3.connect(caminho) as c:
        c.execute("CREATE TABLE users (username TEXT, token_version INTEGER, password_hash TEXT, role TEXT)")
        c.execute("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, ts TEXT, event TEXT, username TEXT, ip TEXT, detail TEXT)")
        c.executemany("INSERT INTO users VALUES (?, ?, 'h', 'admin')", usuarios)


def _usuarios(caminho):
    with sqlite3.connect(caminho) as c:
        return c.execute("SELECT username, token_version FROM users ORDER BY username").fetchall()


def test_salvar_copia_o_banco_e_nunca_repete_nome(tmp_path):
    banco = tmp_path / "configrack.db"
    _banco(banco, [("admin", 3)])
    a, b = backup.salvar(banco), backup.salvar(banco)
    assert a != b and a.name.startswith("backup-")
    assert _usuarios(a) == _usuarios(b) == [("admin", 3)]


def test_restaurar_troca_guarda_o_anterior_audita_e_derruba_sessoes(tmp_path):
    banco, origem = tmp_path / "configrack.db", tmp_path / "restore%20um.db"  # nome com % (URI codificada)
    _banco(banco, [("admin", 9), ("novo", 0)])
    _banco(origem, [("admin", 2)])
    seguro = backup.restaurar(banco, origem)
    assert _usuarios(banco) == [("admin", 2 + 9 + 1)]  # acima de qualquer versão já emitida no banco atual
    assert seguro.name.startswith("antes-de-restaurar-") and _usuarios(seguro) == [("admin", 9), ("novo", 0)]
    with sqlite3.connect(banco) as c:
        assert c.execute("SELECT event FROM audit_log").fetchall() == [("backup_restaurado",)]
    assert not list(tmp_path.glob(".restaurando*"))


def test_restaurar_a_mesma_copia_duas_vezes_nao_reativa_sessao(tmp_path):
    banco, origem = tmp_path / "configrack.db", tmp_path / "copia.db"
    _banco(banco, [("admin", 5)])
    _banco(origem, [("admin", 2)])
    backup.restaurar(banco, origem)
    primeira = _usuarios(banco)[0][1]
    with sqlite3.connect(banco) as c:  # login e logout depois da 1ª restauração
        c.execute("UPDATE users SET token_version = token_version + 1")
    backup.restaurar(banco, origem)
    assert _usuarios(banco)[0][1] > primeira + 1  # o token da sessão encerrada não volta a casar


@pytest.mark.parametrize("ddl", ["CREATE TABLE x (y)", "CREATE TABLE users (username TEXT)"])
def test_restaurar_recusa_esquema_incompleto_sem_mexer_no_ativo(tmp_path, ddl):
    banco, outro = tmp_path / "configrack.db", tmp_path / "outro.db"
    _banco(banco, [("admin", 1)])
    with sqlite3.connect(outro) as c:
        c.execute(ddl)
    with pytest.raises(SystemExit):
        backup.restaurar(banco, outro)
    assert _usuarios(banco) == [("admin", 1)] and not list(tmp_path.glob("antes-de-restaurar*"))


def test_restaurar_recusa_o_proprio_banco_ativo(tmp_path):
    banco = tmp_path / "configrack.db"
    _banco(banco, [("admin", 1)])
    with pytest.raises(SystemExit):
        backup.restaurar(banco, banco)


def test_restaurar_com_banco_atual_danificado_exige_confirmacao_e_guarda_os_bytes(tmp_path):
    banco, origem = tmp_path / "configrack.db", tmp_path / "copia.db"
    banco.write_bytes(b"isto nao e um banco sqlite" * 10)
    _banco(origem, [("admin", 2)])
    with pytest.raises(SystemExit):
        backup.restaurar(banco, origem)  # sem a confirmação, nada muda
    assert banco.read_bytes().startswith(b"isto nao")
    seguro = backup.restaurar(banco, origem, atual_danificado=True)
    assert seguro.read_bytes().startswith(b"isto nao") and _usuarios(banco)[0][1] > 1_000_000_000


def test_duas_restauracoes_nao_correm_juntas(tmp_path):
    banco, origem = tmp_path / "configrack.db", tmp_path / "copia.db"
    _banco(banco, [("admin", 1)])
    _banco(origem, [("admin", 2)])
    (tmp_path / ".restaurar.lock").touch()  # outra restauração em andamento
    with pytest.raises(SystemExit):
        backup.restaurar(banco, origem)
    assert _usuarios(banco) == [("admin", 1)]


def test_restauracao_vai_tambem_para_o_log_externo_de_auditoria(tmp_path, monkeypatch):
    banco, origem = tmp_path / "configrack.db", tmp_path / "copia.db"
    _banco(banco, [("admin", 1)])
    _banco(origem, [("admin", 2)])
    enviados = []
    monkeypatch.setattr(backup, "_exportar", enviados.append)
    backup.restaurar(banco, origem)
    assert enviados and enviados[0]["event"] == "backup_restaurado"
