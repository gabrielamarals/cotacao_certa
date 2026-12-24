"""Acessos PostgreSQL restritos às consultas do laboratório."""

import os
from typing import Protocol

import psycopg
from psycopg.rows import dict_row


class BancoLeitura(Protocol):
    def verificar(self) -> None: ...
    def listar_pedidos(self) -> list[dict]: ...


class BancoERP:
    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.environ["ERP_DB_DSN"]

    def _conectar(self):
        return psycopg.connect(
            self.dsn, connect_timeout=2,
            options="-c statement_timeout=2000",
            row_factory=dict_row,
        )

    def verificar(self) -> None:
        with self._conectar() as conexao:
            conexao.execute("SELECT 1").fetchone()

    def listar_pedidos(self) -> list[dict]:
        with self._conectar() as conexao:
            return conexao.execute(
                """
                SELECT id, cliente, status, total_centavos
                FROM pedidos
                ORDER BY id
                LIMIT 100
                """
            ).fetchall()


class SondaPostgres:
    """O observador utiliza identidade própria, sem acesso aos pedidos."""

    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.environ["MONITOR_DB_DSN"]

    def verificar(self) -> None:
        with psycopg.connect(
            self.dsn, connect_timeout=2, options="-c statement_timeout=2000",
        ) as conexao:
            conexao.execute("SELECT 1").fetchone()
