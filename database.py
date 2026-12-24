"""Conexões, migração inicial e transações do banco local do ResolveAI."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from data import ALIASES_SERVICOS, CHAMADOS, CLASSIFICACAO_INICIAL, SERVICOS
from normalizacao import normalizar_texto

BANCO_PADRAO = Path(__file__).with_name("resolveai.db")
VERSAO_SCHEMA = 4

SCHEMA = (
    """
    CREATE TABLE servicos (
        nome TEXT PRIMARY KEY,
        status TEXT NOT NULL CHECK (status IN ('operacional', 'instavel', 'indisponivel')),
        detalhes TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE aliases_servicos (
        alias TEXT NOT NULL,
        servico TEXT NOT NULL REFERENCES servicos(nome),
        PRIMARY KEY (alias, servico)
    )
    """,
    """
    CREATE TABLE chamados (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        servico TEXT NOT NULL REFERENCES servicos(nome),
        status TEXT NOT NULL CHECK (status IN ('aberto', 'em_atendimento', 'resolvido')),
        prioridade TEXT NOT NULL CHECK (prioridade IN ('baixa', 'media', 'alta')),
        resumo TEXT NOT NULL CHECK (length(trim(resumo)) BETWEEN 1 AND 500),
        resumo_normalizado TEXT NOT NULL,
        tipo TEXT NOT NULL CHECK (tipo IN (
            'falha_acesso', 'intermitencia', 'indisponibilidade',
            'configuracao', 'desempenho', 'erro_aplicacao', 'outro'
        )),
        escopo TEXT NOT NULL CHECK (length(escopo) > 0),
        criado_em TEXT,
        autor TEXT
    )
    """,
    """
    CREATE UNIQUE INDEX incidente_ativo_unico
    ON chamados (servico, tipo, escopo)
    WHERE status IN ('aberto', 'em_atendimento')
    """,
    """
    CREATE UNIQUE INDEX resumo_ativo_unico
    ON chamados (servico, escopo, resumo_normalizado)
    WHERE status IN ('aberto', 'em_atendimento')
    """,
    """
    CREATE TABLE observacoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chamado_id INTEGER NOT NULL REFERENCES chamados(id),
        texto TEXT NOT NULL CHECK (length(trim(texto)) BETWEEN 1 AND 2000),
        autor TEXT NOT NULL,
        criado_em TEXT NOT NULL,
        solicitacao_id TEXT NOT NULL,
        UNIQUE (chamado_id, solicitacao_id, texto)
    )
    """,
    """
    CREATE TABLE auditoria (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        momento TEXT NOT NULL,
        solicitacao_id TEXT NOT NULL,
        execucao_id TEXT NOT NULL,
        usuario TEXT NOT NULL,
        perfil TEXT NOT NULL,
        ferramenta TEXT NOT NULL,
        evento TEXT NOT NULL,
        argumentos TEXT NOT NULL,
        codigo_resultado TEXT,
        chamado_id TEXT
    )
    """,
)


# A migração v2 adiciona a base de conhecimento ao banco existente.
SCHEMA_RAG = (
    """
    CREATE TABLE documentos (
        id TEXT PRIMARY KEY,
        servico TEXT NOT NULL REFERENCES servicos(nome),
        titulo TEXT NOT NULL,
        caminho TEXT NOT NULL UNIQUE,
        versao TEXT NOT NULL,
        indexado_em TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE chunks (
        id TEXT PRIMARY KEY,
        documento_id TEXT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
        ordem INTEGER NOT NULL CHECK (ordem >= 1),
        secao TEXT NOT NULL,
        texto TEXT NOT NULL CHECK (length(trim(texto)) > 0),
        embedding BLOB NOT NULL,
        dimensao INTEGER NOT NULL CHECK (dimensao > 0),
        modelo TEXT NOT NULL,
        digest_modelo TEXT NOT NULL,
        configuracao TEXT NOT NULL,
        UNIQUE (documento_id, ordem),
        CHECK (length(embedding) = dimensao * 4)
    )
    """,
    "ALTER TABLE auditoria ADD COLUMN referencias TEXT",
)


SCHEMA_INVESTIGACAO = (
    "ALTER TABLE auditoria ADD COLUMN cenario TEXT",
    "ALTER TABLE auditoria ADD COLUMN duracao_ms REAL",
)


SCHEMA_ORQUESTRACAO = (
    """
    CREATE TABLE threads_grafo (
        id TEXT PRIMARY KEY,
        usuario TEXT NOT NULL,
        modo TEXT NOT NULL,
        fonte TEXT,
        criado_em TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE solicitacoes_grafo (
        id TEXT PRIMARY KEY,
        thread_id TEXT NOT NULL REFERENCES threads_grafo(id),
        rodadas INTEGER NOT NULL DEFAULT 0,
        chamadas INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE operacoes_escrita (
        id TEXT PRIMARY KEY,
        solicitacao_id TEXT NOT NULL,
        thread_id TEXT REFERENCES threads_grafo(id),
        usuario TEXT NOT NULL,
        perfil TEXT NOT NULL,
        ferramenta TEXT NOT NULL,
        argumentos TEXT NOT NULL,
        preparacao TEXT NOT NULL,
        estado TEXT NOT NULL CHECK (estado IN ('pendente', 'aprovada', 'cancelada', 'concluida', 'recusada')),
        resultado TEXT,
        criado_em TEXT NOT NULL
    )
    """,
)


def agora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BancoDados:
    def __init__(self, caminho: str | Path | None = None):
        self.caminho = Path(caminho) if caminho is not None else BANCO_PADRAO

    @contextmanager
    def transacao(self, *, escrita: bool = False) -> Iterator[sqlite3.Connection]:
        """Confirma todas as mudanças juntas ou desfaz a transação inteira."""
        conexao = sqlite3.connect(self.caminho, timeout=5, isolation_level=None)
        conexao.row_factory = sqlite3.Row
        try:
            conexao.execute("PRAGMA foreign_keys = ON")
            conexao.execute("BEGIN IMMEDIATE" if escrita else "BEGIN")
            yield conexao
            conexao.commit()
        except BaseException:
            conexao.rollback()
            raise
        finally:
            conexao.close()

    def inicializar(self) -> None:
        """Migra o esquema preservando os dados operacionais já registrados."""
        with self.transacao(escrita=True) as conexao:
            versao = conexao.execute("PRAGMA user_version").fetchone()[0]
            if versao == VERSAO_SCHEMA:
                return
            if versao not in (0, 1, 2, 3):
                raise RuntimeError(f"Versão de banco de dados não suportada: {versao}.")

            if versao == 0:
                self._criar_schema_inicial(conexao)

            if versao < 2:
                for comando in SCHEMA_RAG:
                    conexao.execute(comando)

            if versao < 3:
                for comando in SCHEMA_INVESTIGACAO:
                    conexao.execute(comando)
            for comando in SCHEMA_ORQUESTRACAO:
                conexao.execute(comando)
            conexao.execute(f"PRAGMA user_version = {VERSAO_SCHEMA}")

    @staticmethod
    def _criar_schema_inicial(conexao: sqlite3.Connection) -> None:
        for comando in SCHEMA:
            conexao.execute(comando)

        for nome, dados in SERVICOS.items():
            conexao.execute(
                "INSERT INTO servicos (nome, status, detalhes) VALUES (?, ?, ?)",
                (nome, dados["status"], dados["detalhes"]),
            )

        for alias, servicos in ALIASES_SERVICOS.items():
            for servico in servicos:
                conexao.execute(
                    "INSERT INTO aliases_servicos (alias, servico) VALUES (?, ?)",
                    (normalizar_texto(alias), servico),
                )

        for chamado in CHAMADOS:
            tipo, escopo = CLASSIFICACAO_INICIAL[chamado["id"]]
            conexao.execute(
                """
                INSERT INTO chamados (
                    id, servico, status, prioridade, resumo, resumo_normalizado, tipo, escopo
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(chamado["id"].removeprefix("CH-")),
                    chamado["servico"], chamado["status"], chamado["prioridade"],
                    chamado["resumo"], normalizar_texto(chamado["resumo"]), tipo, escopo,
                ),
            )
