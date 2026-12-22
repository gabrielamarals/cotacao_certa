"""Interface de terminal do ResolveAI."""

import argparse
import json
import sqlite3
from getpass import getuser
from pathlib import Path

from ollama import Client

from agent import responder_solicitacao
from autorizacao import ContextoUsuario, PERMISSOES, PropostaEscrita
from database import BancoDados
from tools import ExecutorFerramentas


def mostrar_ferramenta(nome: str, argumentos: object, resultado: dict) -> None:
    print(f"  [Ferramenta] {nome}({json.dumps(argumentos, ensure_ascii=False)})")
    print(f"  [Resultado] {json.dumps(resultado, ensure_ascii=False)}")


def solicitar_confirmacao(proposta: PropostaEscrita) -> bool:
    dados = dict(proposta.preparacao.argumentos)
    print("\n--- OPERAÇÃO PENDENTE ---")
    if proposta.ferramenta == "criar_chamado":
        print("Ação: Criar chamado")
        print(f"Serviço: {dados['servico']}")
        print(f"Prioridade: {dados['prioridade']}")
        print(f"Tipo: {dados['tipo']}")
        print(f"Escopo: {dados['escopo']}")
        print("Resumo:", json.dumps(dados["resumo"], ensure_ascii=False))
        if proposta.preparacao.relacionados:
            print("\nChamados ativos no mesmo serviço:")
            for chamado in proposta.preparacao.relacionados:
                print(f"  {chamado.id} | {chamado.tipo} | {chamado.escopo} | {chamado.resumo}")
            print("Confirme apenas se o problema proposto for um incidente distinto.")
    else:
        chamado = proposta.preparacao.relacionados[0]
        print(f"Ação: Adicionar observação ao chamado {chamado.id}")
        print(f"Chamado: {chamado.resumo}")
        print("Observação:", json.dumps(dados["texto"], ensure_ascii=False))

    return input("Confirma esta operação? [s/N] ").strip().casefold() in {"s", "sim"}


def main() -> None:
    parser = argparse.ArgumentParser(description="ResolveAI 0.3 - Suporte técnico N1")
    parser.add_argument("--perfil", choices=tuple(PERMISSOES), default="operador_n1")
    parser.add_argument("--banco", type=Path, help="Caminho opcional para um banco SQLite.")
    opcoes = parser.parse_args()

    # A identidade vem do ambiente local, e o perfil é configurado ao iniciar o programa.
    contexto = ContextoUsuario(getuser(), opcoes.perfil)
    try:
        executor = ExecutorFerramentas(BancoDados(opcoes.banco), contexto, solicitar_confirmacao)
    except (sqlite3.Error, RuntimeError):
        print("Não foi possível inicializar o banco de dados do ResolveAI.")
        return

    cliente = Client(host="http://127.0.0.1:11434", timeout=120)
    historico = []
    print("ResolveAI 0.3 | Suporte técnico N1")
    print(f"Perfil: {contexto.perfil}")
    print("Descreva seu problema ou digite 'sair' para encerrar.")

    try:
        while True:
            solicitacao = input("\nVocê: ").strip()
            if solicitacao.casefold() == "sair":
                break
            if not solicitacao:
                continue

            print("ResolveAI está analisando...", flush=True)
            resposta = responder_solicitacao(
                solicitacao, cliente, ao_executar_ferramenta=mostrar_ferramenta,
                executor=executor, historico=historico,
            )
            print(f"\nResolveAI: {resposta}")
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        cliente.close()

    print("Atendimento encerrado.")


if __name__ == "__main__":
    main()
