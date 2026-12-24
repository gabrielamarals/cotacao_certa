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
from diagnostico import formatar_diagnostico
from infraestrutura_real import InfraestruturaReal
from investigacao import investigar
from simulador import InfraestruturaSimulada, catalogo_cenarios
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
    parser = argparse.ArgumentParser(description="ResolveAI 0.5 - Suporte técnico N1 e investigação N2")
    parser.add_argument("--perfil", choices=tuple(PERMISSOES), default="operador_n1")
    parser.add_argument("--banco", type=Path, help="Caminho opcional para um banco SQLite.")
    parser.add_argument("--modo", choices=("n1", "n2"), default="n1")
    parser.add_argument("--cenario", help="Identificador de cenário N2, como CEN-001.")
    parser.add_argument("--infraestrutura", choices=("simulada", "real"), help="Fonte de evidências no modo N2. Padrão: simulada.")
    parser.add_argument("--listar-cenarios", action="store_true", help="Lista os cenários simulados.")
    opcoes = parser.parse_args()

    if opcoes.listar_cenarios:
        for cenario in catalogo_cenarios():
            print(f"{cenario['id']} — {cenario['relato']}")
        return
    if opcoes.cenario and opcoes.modo != "n2":
        parser.error("Use --modo n2 para selecionar um cenário de investigação.")
    if opcoes.infraestrutura and opcoes.modo != "n2":
        parser.error("Use --modo n2 para selecionar a infraestrutura.")
    if opcoes.cenario and opcoes.infraestrutura == "real":
        parser.error("A infraestrutura real não usa identificadores de cenários simulados.")
    simulador = None
    infraestrutura_real = None
    if opcoes.modo == "n2":
        if opcoes.infraestrutura == "real":
            infraestrutura_real = InfraestruturaReal()
        else:
            try:
                simulador = InfraestruturaSimulada.carregar(opcoes.cenario or "CEN-001")
            except ValueError as erro:
                parser.error(str(erro))

    # A identidade vem do ambiente local, e o perfil é configurado ao iniciar o programa.
    contexto = ContextoUsuario(getuser(), opcoes.perfil)
    try:
        executor = ExecutorFerramentas(BancoDados(opcoes.banco), contexto, solicitar_confirmacao,
                                        simulador=simulador, infraestrutura_real=infraestrutura_real)
    except (sqlite3.Error, RuntimeError):
        print("Não foi possível inicializar o banco de dados do ResolveAI.")
        return

    cliente = None if executor.infraestrutura else Client(host="http://127.0.0.1:11434", timeout=120)
    historico = []
    if simulador:
        print("ResolveAI 0.5 | Investigação N2 — laboratório simulado")
        print(f"Cenário {simulador.id}: {simulador.relato}")
        print("Digite 'investigar' para usar o relato do cenário, ou descreva outro problema.")
    elif infraestrutura_real:
        print("ResolveAI 0.5 | Investigação N2 — laboratório real (ERP e PostgreSQL)")
    else:
        print("ResolveAI 0.5 | Suporte técnico N1")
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
            if executor.infraestrutura:
                relato = simulador.relato if simulador and solicitacao.casefold() == "investigar" else solicitacao
                resultado = investigar(relato, executor, ao_executar_ferramenta=mostrar_ferramenta)
                print("\n" + formatar_diagnostico(resultado.diagnostico))
                print(f"\n{resultado.rodadas} consultas ao modelo | {len(resultado.chamadas)} ferramentas | "
                      f"{resultado.latencia_ms / 1000:.1f}s")
                iniciadas = sum(c["origem"].startswith("modelo") for c in resultado.chamadas)
                print(f"Chamadas sugeridas pelo modelo: {iniciadas} | "
                      f"Verificações de cobertura: {len(resultado.chamadas) - iniciadas}")
                if resultado.falhas:
                    print("Eventos da investigação:", ", ".join(resultado.falhas))
            else:
                resposta = responder_solicitacao(
                    solicitacao, cliente, ao_executar_ferramenta=mostrar_ferramenta,
                    executor=executor, historico=historico,
                )
                print(f"\nResolveAI: {resposta}")
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        if cliente is not None:
            cliente.close()

    print("Atendimento encerrado.")


if __name__ == "__main__":
    main()
