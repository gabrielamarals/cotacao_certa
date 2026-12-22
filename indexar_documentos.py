"""Comando de manutenção para criar ou atualizar a base de conhecimento."""

import argparse
import sqlite3
from pathlib import Path

from database import BancoDados
from embeddings import EmbeddingOllama, ErroEmbeddings
from rag import PASTA_CONHECIMENTO, ErroRAG, indexar_documentos


def main() -> int:
    parser = argparse.ArgumentParser(description="Indexar a documentação técnica do ResolveAI")
    parser.add_argument("--banco", type=Path, help="Caminho opcional do SQLite.")
    parser.add_argument("--pasta", type=Path, default=PASTA_CONHECIMENTO, help="Pasta com os manuais Markdown.")
    args = parser.parse_args()

    try:
        resultado = indexar_documentos(BancoDados(args.banco), EmbeddingOllama(), args.pasta)
    except (ErroRAG, ErroEmbeddings, sqlite3.Error, RuntimeError) as erro:
        print(f"Não foi possível indexar os documentos: {erro}")
        return 1

    estado = "Índice reutilizado" if resultado["reutilizado"] else "Indexação concluída"
    print(f"{estado} | {resultado['documentos']} documentos | {resultado['chunks']} chunks | {resultado['dimensao']} dimensões")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
