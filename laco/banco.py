"""Banco de dados do Laço (SQLite, no arquivo dados/laco.db).

Antes, tudo ficava num arquivo de uma família só (dados/estado_demo.json). Agora o Laço guarda:
- famílias: cada uma com tudo o que o Laço sabe dela (o "estado"), separada das outras;
- contas: quem entra no Laço, com e-mail e senha (a senha nunca é guardada, só um "resumo" que não dá para
  desfazer, o hash);
- membros: qual conta cuida de qual família (e quem ela é lá dentro: a Ana, por exemplo);
- sessões: o "crachá" de quem já entrou, para não pedir a senha a cada clique (expira em 30 dias);
- dispositivos: o token de cada relógio, ligado à família dele;
- registro: quem entrou, saiu, exportou ou excluiu (sem nenhum dado de saúde, só a ação; pede a LGPD).

O SQLite já vem com o Python: não precisa instalar nada. Quando o Laço tiver muitas famílias, a troca para um
banco num servidor (como o PostgreSQL) acontece só neste arquivo: o resto do código continua igual.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

from pydantic import ValidationError
from werkzeug.security import check_password_hash, generate_password_hash

from .modelos import Estado

ID_DEMO = "demo"
DIAS_SESSAO = 30
SENHA_MINIMA = 8

ESQUEMA = """
CREATE TABLE IF NOT EXISTS familias (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    demo INTEGER NOT NULL DEFAULT 0,
    versao INTEGER NOT NULL,
    revisao INTEGER NOT NULL DEFAULT 1,
    criada_em TEXT NOT NULL,
    atualizada_em TEXT NOT NULL,
    estado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contas (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    criada_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS membros (
    conta_id TEXT NOT NULL REFERENCES contas(id) ON DELETE CASCADE,
    familia_id TEXT NOT NULL REFERENCES familias(id) ON DELETE CASCADE,
    pessoa_id TEXT NOT NULL,
    PRIMARY KEY (conta_id, familia_id)
);
CREATE TABLE IF NOT EXISTS sessoes (
    token_hash TEXT PRIMARY KEY,
    conta_id TEXT NOT NULL REFERENCES contas(id) ON DELETE CASCADE,
    familia_id TEXT NOT NULL REFERENCES familias(id) ON DELETE CASCADE,
    criada_em TEXT NOT NULL,
    expira_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dispositivos (
    token_hash TEXT PRIMARY KEY,
    familia_id TEXT NOT NULL REFERENCES familias(id) ON DELETE CASCADE,
    nome TEXT NOT NULL,
    criado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registro (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL,
    familia_id TEXT,
    conta_id TEXT,
    acao TEXT NOT NULL
);
"""

# Um hash qualquer: quando o e-mail não existe, o Laço confere a senha contra ele mesmo assim. Assim a resposta
# demora o mesmo tempo, e ninguém descobre quais e-mails têm conta só medindo a demora.
_HASH_FALSO = generate_password_hash("senha-que-ninguem-usa")


class EmailJaUsado(ValueError):
    pass


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resumo(token: str) -> str:
    """O banco guarda só o resumo (SHA-256) do token: quem copiar o banco não consegue entrar com ele."""
    return hashlib.sha256(token.encode()).hexdigest()


def email_normal(email: str) -> str:
    return (email or "").strip().lower()


def email_valido(email: str) -> bool:
    email = email_normal(email)
    if len(email) > 200 or email.count("@") != 1:
        return False
    usuario, dominio = email.split("@")
    return bool(usuario) and "." in dominio and not dominio.startswith(".") and " " not in email


class Banco:
    def __init__(self, caminho: Path):
        self.caminho = Path(caminho)
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self._trava = threading.Lock()     # um escritor de cada vez (o SQLite prefere assim)
        # Se o programa for copiado para outro processo (o gunicorn faz isso), a cópia ganha uma trava nova:
        # uma trava copiada no meio do uso ficaria fechada para sempre.
        if hasattr(os, "register_at_fork"):
            os.register_at_fork(after_in_child=self._trava_nova)
        with self._conexao() as con:
            con.executescript(ESQUEMA)
            con.execute("PRAGMA journal_mode=WAL")   # leituras não esperam as escritas

    def _trava_nova(self) -> None:
        self._trava = threading.Lock()

    @contextmanager
    def _conexao(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.caminho, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with self._trava:
                yield con
                con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    # ------------------------------------------------------------------
    # Famílias
    # ------------------------------------------------------------------
    def criar_familia(self, estado: Estado, demo: bool = False, familia_id: Optional[str] = None) -> str:
        familia_id = familia_id or secrets.token_hex(8)
        agora = _agora()
        with self._conexao() as con:
            con.execute("INSERT INTO familias (id, nome, demo, versao, criada_em, atualizada_em, estado) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (familia_id, estado.familia.nome_laco, int(demo), estado.versao, agora, agora,
                         estado.model_dump_json()))
        return familia_id

    def existe(self, familia_id: str) -> bool:
        with self._conexao() as con:
            return con.execute("SELECT 1 FROM familias WHERE id = ?", (familia_id,)).fetchone() is not None

    def info(self, familia_id: str) -> Optional[dict]:
        with self._conexao() as con:
            linha = con.execute("SELECT id, nome, demo, versao FROM familias WHERE id = ?", (familia_id,)).fetchone()
        return dict(linha) if linha else None

    def carregar(self, familia_id: str) -> Optional[Estado]:
        """O estado da família, ou None se não existir ou não der para ler (arquivo de uma versão muito antiga)."""
        with self._conexao() as con:
            linha = con.execute("SELECT estado FROM familias WHERE id = ?", (familia_id,)).fetchone()
        if linha is None:
            return None
        try:
            return Estado.model_validate_json(linha["estado"])
        except (ValidationError, ValueError):
            return None

    def salvar(self, familia_id: str, estado: Estado) -> Optional[int]:
        """Grava e devolve a revisão nova (um contador que sobe a cada gravação)."""
        with self._conexao() as con:
            con.execute("UPDATE familias SET nome = ?, versao = ?, atualizada_em = ?, estado = ?, revisao = revisao + 1 "
                        "WHERE id = ?",
                        (estado.familia.nome_laco, estado.versao, _agora(), estado.model_dump_json(), familia_id))
            linha = con.execute("SELECT revisao FROM familias WHERE id = ?", (familia_id,)).fetchone()
        return linha["revisao"] if linha else None

    def revisao(self, familia_id: str) -> Optional[int]:
        """Se outro processo do Laço gravou a família depois de nós, a revisão no banco é maior que a nossa."""
        with self._conexao() as con:
            linha = con.execute("SELECT revisao FROM familias WHERE id = ?", (familia_id,)).fetchone()
        return linha["revisao"] if linha else None

    def substituir(self, familia_id: str, estado: Estado) -> Optional[int]:
        """Troca tudo (usado para reiniciar a família de demonstração)."""
        return self.salvar(familia_id, estado)

    def apagar_familia(self, familia_id: str) -> None:
        with self._conexao() as con:
            con.execute("DELETE FROM familias WHERE id = ?", (familia_id,))

    def visitas(self) -> list[dict]:
        """As famílias de visitantes da vitrine (demonstração online), da mais antiga para a mais nova."""
        with self._conexao() as con:
            return [dict(l) for l in con.execute(
                "SELECT id, criada_em FROM familias WHERE id LIKE 'visita-%' ORDER BY criada_em, rowid")]

    def ids_familias(self) -> list[str]:
        with self._conexao() as con:
            return [l["id"] for l in con.execute("SELECT id FROM familias ORDER BY demo DESC, criada_em")]

    # ------------------------------------------------------------------
    # Contas e login
    # ------------------------------------------------------------------
    def criar_conta(self, email: str, nome: str, senha: str) -> str:
        email = email_normal(email)
        conta_id = secrets.token_hex(8)
        try:
            with self._conexao() as con:
                con.execute("INSERT INTO contas (id, email, nome, senha_hash, criada_em) VALUES (?, ?, ?, ?, ?)",
                            (conta_id, email, nome.strip()[:80], generate_password_hash(senha), _agora()))
        except sqlite3.IntegrityError as erro:
            raise EmailJaUsado(email) from erro
        return conta_id

    def conta(self, conta_id: str) -> Optional[dict]:
        with self._conexao() as con:
            linha = con.execute("SELECT id, email, nome FROM contas WHERE id = ?", (conta_id,)).fetchone()
        return dict(linha) if linha else None

    def conferir_senha(self, email: str, senha: str) -> Optional[dict]:
        with self._conexao() as con:
            linha = con.execute("SELECT id, email, nome, senha_hash FROM contas WHERE email = ?",
                                (email_normal(email),)).fetchone()
        if linha is None:
            check_password_hash(_HASH_FALSO, senha or "")
            return None
        if not check_password_hash(linha["senha_hash"], senha or ""):
            return None
        return {"id": linha["id"], "email": linha["email"], "nome": linha["nome"]}

    def ligar(self, conta_id: str, familia_id: str, pessoa_id: str) -> None:
        with self._conexao() as con:
            con.execute("INSERT OR REPLACE INTO membros (conta_id, familia_id, pessoa_id) VALUES (?, ?, ?)",
                        (conta_id, familia_id, pessoa_id))

    def familias_da_conta(self, conta_id: str) -> list[dict]:
        with self._conexao() as con:
            return [dict(l) for l in con.execute(
                "SELECT f.id, f.nome, m.pessoa_id FROM membros m JOIN familias f ON f.id = m.familia_id "
                "WHERE m.conta_id = ? ORDER BY f.criada_em", (conta_id,))]

    def abrir_sessao(self, conta_id: str, familia_id: str) -> str:
        token = secrets.token_urlsafe(32)
        agora = datetime.now(timezone.utc)
        with self._conexao() as con:
            con.execute("DELETE FROM sessoes WHERE expira_em < ?", (agora.isoformat(timespec="seconds"),))
            con.execute("INSERT INTO sessoes (token_hash, conta_id, familia_id, criada_em, expira_em) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (_resumo(token), conta_id, familia_id, agora.isoformat(timespec="seconds"),
                         (agora + timedelta(days=DIAS_SESSAO)).isoformat(timespec="seconds")))
        return token

    def sessao(self, token: str) -> Optional[dict]:
        """Quem é o dono deste crachá (e de qual família), se ele ainda valer."""
        if not token:
            return None
        with self._conexao() as con:
            linha = con.execute(
                "SELECT s.conta_id, s.familia_id, s.expira_em, c.nome, c.email, m.pessoa_id FROM sessoes s "
                "JOIN contas c ON c.id = s.conta_id "
                "JOIN membros m ON m.conta_id = s.conta_id AND m.familia_id = s.familia_id "
                "WHERE s.token_hash = ?", (_resumo(token),)).fetchone()
        if linha is None or linha["expira_em"] < _agora():
            return None
        return dict(linha)

    def fechar_sessao(self, token: str) -> None:
        with self._conexao() as con:
            con.execute("DELETE FROM sessoes WHERE token_hash = ?", (_resumo(token or ""),))

    def excluir_conta(self, conta_id: str) -> list[str]:
        """Apaga a conta e as famílias em que ela era a única pessoa com conta (o direito de apagar, da LGPD).
        Devolve os ids das famílias apagadas."""
        with self._conexao() as con:
            sozinhas = [l["familia_id"] for l in con.execute(
                "SELECT familia_id FROM membros WHERE conta_id = ? AND familia_id NOT IN "
                "(SELECT familia_id FROM membros WHERE conta_id <> ?)", (conta_id, conta_id))]
            for familia_id in sozinhas:
                con.execute("DELETE FROM familias WHERE id = ? AND demo = 0", (familia_id,))
            con.execute("DELETE FROM contas WHERE id = ?", (conta_id,))
        return sozinhas

    # ------------------------------------------------------------------
    # Relógios (dispositivos)
    # ------------------------------------------------------------------
    def criar_dispositivo(self, familia_id: str, nome: str) -> str:
        """Gera o token de um relógio. O token aparece uma vez só (o banco guarda só o resumo dele)."""
        token = "laco_" + secrets.token_urlsafe(32)
        with self._conexao() as con:
            con.execute("INSERT INTO dispositivos (token_hash, familia_id, nome, criado_em) VALUES (?, ?, ?, ?)",
                        (_resumo(token), familia_id, nome.strip()[:60] or "Relógio", _agora()))
        return token

    def familia_do_dispositivo(self, token: str) -> Optional[str]:
        if not token:
            return None
        with self._conexao() as con:
            linha = con.execute("SELECT familia_id FROM dispositivos WHERE token_hash = ?",
                                (_resumo(token),)).fetchone()
        return linha["familia_id"] if linha else None

    def tem_dispositivos(self) -> bool:
        with self._conexao() as con:
            return con.execute("SELECT 1 FROM dispositivos LIMIT 1").fetchone() is not None

    def dispositivos(self, familia_id: str) -> list[dict]:
        with self._conexao() as con:
            return [dict(l) for l in con.execute(
                "SELECT nome, criado_em FROM dispositivos WHERE familia_id = ? ORDER BY criado_em", (familia_id,))]

    # ------------------------------------------------------------------
    # Registro (quem fez o quê; nunca dados de saúde)
    # ------------------------------------------------------------------
    def registrar(self, acao: str, familia_id: Optional[str] = None, conta_id: Optional[str] = None) -> None:
        with self._conexao() as con:
            con.execute("INSERT INTO registro (quando, familia_id, conta_id, acao) VALUES (?, ?, ?, ?)",
                        (_agora(), familia_id, conta_id, acao[:80]))

    def ultimos_registros(self, familia_id: str, quantos: int = 20) -> list[dict]:
        with self._conexao() as con:
            return [dict(l) for l in con.execute(
                "SELECT quando, acao FROM registro WHERE familia_id = ? ORDER BY id DESC LIMIT ?",
                (familia_id, quantos))]
