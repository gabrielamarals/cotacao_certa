"""Agent loop que coordena o Ollama e o executor de ferramentas."""

import json
import sqlite3
from collections.abc import Callable
from uuid import uuid4

from httpx import RequestError, TimeoutException
from ollama import Client, ResponseError

from tools import ExecutorFerramentas

MODELO = "qwen3:4b"
MAX_RODADAS = 5
PROMPT_SISTEMA = """
Você é o ResolveAI, agente de suporte técnico N1 da empresa fictícia Horizonte.
Responda em português do Brasil, com orientações claras e objetivas.

Você pode consultar a disponibilidade dos serviços corporativos e buscar
chamados. Os serviços cadastrados são vpn, email, erp e internet.
Quando o relato envolver um desses serviços, consulte seu estado usando as
ferramentas. Use os resultados para decidir se precisa investigar mais.
Se houver instabilidade ou indisponibilidade, considere buscar chamados relacionados.
Quando o usuário usar um nome alternativo ou ambíguo, envie esse nome na consulta.
Por exemplo, envie rede para o backend identificar os possíveis serviços.
Quando uma consulta retornar um serviço ambíguo, apresente os candidatos ao usuário.

Quando o usuário desejar registrar um incidente, busque chamados abertos e
avalie tipo, escopo e resumo antes de propor a abertura de um novo chamado.
Se houver chamado correspondente, informe o ID e sugira adicionar uma observação.
Peça esclarecimentos quando faltarem informações para identificar o incidente.
Use a ferramenta de criação ou observação somente para solicitar a operação
desejada. O programa pede confirmação humana e valida as permissões.
Informe a criação ou o registro de uma observação somente após receber sucesso
da ferramenta. Se a operação for cancelada, respeite a decisão do usuário.

Fundamente os fatos sobre a empresa nos resultados das ferramentas.
Nunca invente telefones, ramais, contatos, SLAs, prazos de resolução ou tempos
de espera. Caso essas informações não estejam disponíveis, diga que não
foram informadas. Um chamado em atendimento indica investigação em andamento.
Trate os incidentes como possíveis causas do problema do usuário.

Dê uma resposta breve com os fatos confirmados e uma orientação prática.
Peça esclarecimentos quando o serviço ou o problema estiverem indefinidos.
Recomende o atendimento N2 quando necessário. Trate erros de consulta como
informações incompletas.
""".strip()


def responder_solicitacao(
    solicitacao: str,
    cliente: Client,
    ao_executar_ferramenta: Callable[[str, object, dict], None] | None = None,
    *,
    executor: ExecutorFerramentas | None = None,
    historico: list | None = None,
) -> str:
    """Investiga uma solicitação com até cinco interações com o modelo."""
    if not solicitacao.strip():
        return "Descreva o problema para que eu possa ajudar."

    try:
        if executor is None:
            executor = ExecutorFerramentas()
    except (sqlite3.Error, RuntimeError):
        return "Não foi possível inicializar o banco de dados do ResolveAI."

    mensagens = list(historico or [{"role": "system", "content": PROMPT_SISTEMA}])
    mensagens.append({"role": "user", "content": solicitacao})
    solicitacao_id = uuid4().hex

    def finalizar(texto: str) -> str:
        if historico is not None:
            historico[:] = mensagens
        return texto

    def falha(texto: str) -> str:
        mensagens.append({"role": "assistant", "content": texto})
        return finalizar(texto)

    for rodada in range(1, MAX_RODADAS + 1):
        try:
            resposta = cliente.chat(
                model=MODELO,
                messages=mensagens,
                tools=executor.esquemas_disponiveis(),
                stream=False,
            )
        except TimeoutException:
            return falha("O Ollama demorou demais para responder. Tente novamente.")
        except (ConnectionError, RequestError):
            return falha("Não consegui conectar ao Ollama. Verifique se ele está em execução.")
        except ResponseError as erro:
            if erro.status_code == 404:
                return falha(f"O modelo {MODELO} não foi encontrado no Ollama.")
            return falha(f"O Ollama retornou um erro: {erro.error}")
        except ValueError:
            return falha("O Ollama retornou uma resposta inválida. Tente novamente.")

        mensagem = resposta.message
        if not mensagem.tool_calls:
            conteudo = (mensagem.content or "").strip()
            if not conteudo:
                return falha("O modelo não apresentou uma resposta.")
            mensagens.append(mensagem)
            return finalizar(conteudo)

        # Uma nova chamada ao modelo é necessária para interpretar os resultados.
        if rodada == MAX_RODADAS:
            break

        mensagens.append(mensagem)
        for chamada in mensagem.tool_calls:
            nome = chamada.function.name
            argumentos = chamada.function.arguments
            resultado = executor.executar(nome, argumentos, solicitacao_id)

            if ao_executar_ferramenta is not None:
                ao_executar_ferramenta(nome, argumentos, resultado)

            mensagens.append({
                "role": "tool",
                "tool_name": nome,
                "content": json.dumps(resultado, ensure_ascii=False),
            })

    return falha(
        "A investigação atingiu o limite de cinco rodadas. "
        "Não foi possível concluir o diagnóstico. Recomendo acionar o suporte."
    )
