"""Eventos JSON estruturados e acesso limitado ao histórico do ERP."""

import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

NOME_LOG = "erp.jsonl"
TAMANHO_LOG = 256 * 1024
COPIAS_LOG = 3
MAX_LOGS = 100


def agora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RegistroEventos:
    def __init__(self, diretorio: Path):
        diretorio.mkdir(parents=True, exist_ok=True)
        self.logger = logging.Logger("resolveai-erp-laboratorio", level=logging.INFO)
        arquivo = RotatingFileHandler(
            diretorio / NOME_LOG, maxBytes=TAMANHO_LOG,
            backupCount=COPIAS_LOG, encoding="utf-8",
        )
        terminal = logging.StreamHandler()
        self.logger.addHandler(arquivo)
        self.logger.addHandler(terminal)

    def emitir(self, evento: str, **campos) -> None:
        self.logger.info(json.dumps({
            "timestamp": agora_utc(), "servico": "erp", "evento": evento, **campos,
        }, ensure_ascii=False, allow_nan=False))

    def fechar(self) -> None:
        for handler in list(self.logger.handlers):
            handler.close()
            self.logger.removeHandler(handler)


def diretorio_logs_padrao() -> Path:
    return Path(os.environ.get("ERP_LOG_DIR", "/var/log/resolveai"))


def ler_eventos(
    diretorio: Path, limite: int, evento: str | None = None,
    desde: datetime | None = None,
) -> list[dict]:
    """Lê exclusivamente os arquivos de log conhecidos e limita o volume consultado."""
    if not 1 <= limite <= MAX_LOGS:
        raise ValueError("O limite deve estar entre 1 e 100.")
    if desde is not None and desde.utcoffset() is None:
        raise ValueError("A data inicial precisa ter fuso horário.")

    registros = []
    nomes = [NOME_LOG, *(f"{NOME_LOG}.{i}" for i in range(1, COPIAS_LOG + 1))]
    for nome in nomes:
        try:
            with (diretorio / nome).open("rb") as arquivo:
                arquivo.seek(0, os.SEEK_END)
                tamanho = arquivo.tell()
                inicio = max(0, tamanho - TAMANHO_LOG)
                arquivo.seek(inicio)
                if inicio:
                    arquivo.readline()
                linhas = arquivo.read(TAMANHO_LOG).splitlines()
        except FileNotFoundError:
            continue  # A aplicação pode estar iniciando ou rotacionando o log.

        for linha in linhas:
            try:
                registro = json.loads(linha)
                if not isinstance(registro, dict) or registro.get("servico") != "erp":
                    continue
                timestamp = datetime.fromisoformat(registro["timestamp"])
                if timestamp.utcoffset() is None:
                    continue
                if evento and registro.get("evento") != evento:
                    continue
                if desde and timestamp < desde:
                    continue
            except (TypeError, ValueError, KeyError, UnicodeError):
                continue
            registros.append((timestamp, registro))

    registros.sort(key=lambda item: item[0], reverse=True)
    return [registro for _, registro in registros[:limite]]
