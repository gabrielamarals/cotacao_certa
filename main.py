"""Interface de terminal do ResolveAI."""

import argparse
import json
import sqlite3
from time import time
from getpass import getuser
from pathlib import Path

from autorizacao import ContextoUsuario, PERMISSOES, PropostaEscrita
from database import BancoDados
from infraestrutura_real import InfraestruturaReal
from cliente_mcp import InfraestruturaMCP
from simulador import InfraestruturaSimulada, catalogo_cenarios
from tools import ExecutorFerramentas
from escritas import proposta_de_dados
from estado_grafo import ContextoGrafo
from sessoes import ErroSessao, SessaoGrafo, consultar_thread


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

    return input("Confirma esta operação? [s/N] (Ctrl+C para pausar) ").strip().casefold() in {"s", "sim"}


def mostrar_resposta(resultado: dict) -> None:
    print("\n" + resultado["resposta"])
    if resultado.get("diagnostico") is not None:
        duracao = time() - resultado["inicio"]
        print(f"\n{resultado['rodadas']} consultas ao modelo | {len(resultado['chamadas'])} ferramentas | {duracao:.1f}s")
        iniciadas = sum(c["origem"].startswith("modelo") for c in resultado["chamadas"])
        print(f"Chamadas sugeridas pelo modelo: {iniciadas} | Verificações de cobertura: {len(resultado['chamadas']) - iniciadas}")
        if resultado["falhas"]:
            print("Eventos da investigação:", ", ".join(resultado["falhas"]))


def concluir_pendencias(sessao: SessaoGrafo, resultado: dict) -> dict:
    while pendencia := sessao.pendencia():
        proposta = proposta_de_dados(pendencia["proposta"])
        aprovado = solicitar_confirmacao(proposta)
        resultado = sessao.retomar(pendencia["operacao_id"], aprovado)
    return resultado


def main() -> None:
    parser = argparse.ArgumentParser(description="ResolveAI 0.7 - Orquestração N1 e N2 com LangGraph")
    parser.add_argument("--perfil", choices=tuple(PERMISSOES), default="operador_n1", help="Permissão local de laboratório, selecionada pelo operador.")
    parser.add_argument("--banco", type=Path, help="Caminho opcional para um banco SQLite.")
    parser.add_argument("--modo", choices=("n1", "n2", "auto"), help="Modo de atendimento (padrão: n1).")
    parser.add_argument("--cenario", help="Identificador de cenário N2, como CEN-001.")
    parser.add_argument("--infraestrutura", choices=("simulada", "real"), help="Fonte de evidências N2.")
    parser.add_argument("--transporte", choices=("local", "mcp"), help="Transporte do laboratório real (padrão: local).")
    parser.add_argument("--thread", help="Identificador de uma sessão existente para continuar.")
    parser.add_argument("--listar-cenarios", action="store_true", help="Lista os cenários simulados.")
    opcoes = parser.parse_args()

    if opcoes.listar_cenarios:
        for cenario in catalogo_cenarios():
            print(f"{cenario['id']} — {cenario['relato']}")
        return
    fontes_reais = {"local": InfraestruturaReal.id, "mcp": InfraestruturaMCP.id}
    contexto = ContextoUsuario(getuser(), opcoes.perfil)
    banco = BancoDados(opcoes.banco)
    try:
        banco.inicializar()
        modo = opcoes.modo or "n1"
        fonte = None
        if opcoes.thread:
            registro = consultar_thread(banco, contexto.usuario, opcoes.thread)
            modo, fonte = registro["modo"], registro["fonte"]
            if opcoes.modo and opcoes.modo != modo:
                raise ErroSessao("O modo precisa corresponder à sessão original.")
            if opcoes.cenario and opcoes.cenario.upper() != fonte:
                raise ErroSessao("O cenário precisa corresponder à sessão original.")
            if opcoes.infraestrutura and opcoes.infraestrutura != ("real" if fonte in fontes_reais.values() else "simulada" if fonte else None):
                raise ErroSessao("A infraestrutura precisa corresponder à sessão original.")
            if opcoes.transporte and fonte != fontes_reais[opcoes.transporte]:
                raise ErroSessao("O transporte precisa corresponder à sessão original.")
        else:
            if opcoes.transporte and opcoes.infraestrutura != "real":
                parser.error("--transporte exige --infraestrutura real.")
            if modo == "n1" and (opcoes.cenario or opcoes.infraestrutura):
                parser.error("Use --modo n2 ou --modo auto para selecionar uma infraestrutura.")
            if opcoes.cenario and opcoes.infraestrutura == "real":
                parser.error("A infraestrutura real não usa identificadores de cenários simulados.")
            if opcoes.infraestrutura == "real":
                fonte = fontes_reais[opcoes.transporte or "local"]
            elif opcoes.cenario or opcoes.infraestrutura == "simulada" or modo == "n2":
                fonte = opcoes.cenario or "CEN-001"
        n1 = ExecutorFerramentas(banco, contexto, solicitar_confirmacao) if modo in {"n1", "auto"} else None
        simulador = InfraestruturaSimulada.carregar(fonte) if fonte and fonte not in fontes_reais.values() else None
        infraestrutura_real = (InfraestruturaMCP() if fonte == InfraestruturaMCP.id else
                               InfraestruturaReal() if fonte == InfraestruturaReal.id else None)
        n2 = ExecutorFerramentas(banco, contexto, simulador=simulador, infraestrutura_real=infraestrutura_real) if fonte else None
        contexto_grafo = ContextoGrafo(n1, n2, ao_executar_ferramenta=mostrar_ferramenta)
        with SessaoGrafo(contexto_grafo, modo, thread_id=opcoes.thread) as sessao:
            print(f"ResolveAI 0.7 | Modo {modo.upper()} | Perfil local: {contexto.perfil}")
            print("Permissões escolhidas no terminal para o laboratório. Autenticação empresarial ausente.")
            print(f"Sessão: {sessao.thread_id}")
            print(f"Para reabrir: main.py --thread {sessao.thread_id}")
            if simulador:
                print(f"Cenário {simulador.id}: {simulador.relato}")
                print("Digite 'investigar' para usar o relato do cenário.")
            elif infraestrutura_real:
                print(f"Monitoramento ERP e PostgreSQL | transporte: {'MCP' if fonte == InfraestruturaMCP.id else 'HTTP local'}")
            try:
                if sessao.estado().next:
                    print("Retomando a execução anterior...", flush=True)
                    mostrar_resposta(concluir_pendencias(sessao, sessao.continuar()))
                print("Descreva seu problema ou digite 'sair' para encerrar.")
                while True:
                    solicitacao = input("\nVocê: ").strip()
                    if solicitacao.casefold() == "sair":
                        break
                    if not solicitacao:
                        continue
                    relato = simulador.relato if simulador and solicitacao.casefold() == "investigar" else solicitacao
                    print("ResolveAI está analisando...", flush=True)
                    resultado = sessao.nova_solicitacao(relato)
                    mostrar_resposta(concluir_pendencias(sessao, resultado))
            except (EOFError, KeyboardInterrupt):
                print(f"\nSessão preservada. Retome com --thread {sessao.thread_id}.")
    except (ErroSessao, sqlite3.Error, ValueError) as erro:
        print(f"Atendimento interrompido: {erro}")
        return
    print("Atendimento encerrado.")


if __name__ == "__main__":
    main()
