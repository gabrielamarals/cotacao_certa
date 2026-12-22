"""Agent loop que coordena o Ollama e as ferramentas do ResolveAI."""

import json
from collections.abc import Callable

from httpx import RequestError, TimeoutException
from ollama import Client, ResponseError

from tools import FERRAMENTAS, executar_ferramenta

MODELO = "qwen3:4b"
MAX_RODADAS = 5
PROMPT_SISTEMA = """
Você é o ResolveAI, agente de suporte técnico N1 da empresa fictícia Horizonte.
Responda em português do Brasil, com orientações claras e objetivas.

Você pode consultar a disponibilidade dos serviços corporativos e buscar
chamados abertos. Os serviços cadastrados são vpn, email, erp e internet.
Quando o relato envolver um desses serviços, consulte seu estado usando as
ferramentas. Use os resultados para decidir se precisa investigar mais.
Se houver instabilidade ou indisponibilidade, considere buscar chamados relacionados.

Fundamente os fatos sobre a empresa nos resultados das ferramentas.
Nunca invente telefones, ramais, contatos, SLAs, prazos de resolução ou tempos
de espera. Caso essas informações não estejam disponíveis, diga que não
foram informadas. Um chamado em atendimento indica investigação em andamento.
Trate os incidentes como possíveis causas do problema do usuário.

Dê uma resposta breve com os fatos confirmados e uma orientação prática.
Peça esclarecimentos quando o serviço ou o problema estiverem indefinidos.
Recomende o atendimento N2 quando necessário. Suas ferramentas apenas
consultam dados. Trate erros de consulta como informações incompletas.
""".strip()


def responder_solicitacao(
    solicitacao: str,
    cliente: Client,
    ao_executar_ferramenta: Callable[[str, object, dict], None] | None = None,
) -> str:
    """Investiga uma solicitação com até cinco interações com o modelo."""
    if not solicitacao.strip():
        return "Descreva o problema para que eu possa ajudar."

    mensagens = [
        {"role": "system", "content": PROMPT_SISTEMA},
        {"role": "user", "content": solicitacao},
    ]

    for rodada in range(1, MAX_RODADAS + 1):
        try:
            # O SDK gera as descrições das ferramentas usando as funções Python.
            resposta = cliente.chat(
                model=MODELO,
                messages=mensagens,
                tools=list(FERRAMENTAS.values()),
                stream=False,
            )
        except TimeoutException:
            return "O Ollama demorou demais para responder. Tente novamente."
        except (ConnectionError, RequestError):
            return "Não consegui conectar ao Ollama. Verifique se ele está em execução."
        except ResponseError as erro:
            if erro.status_code == 404:
                return f"O modelo {MODELO} não foi encontrado no Ollama."
            return f"O Ollama retornou um erro: {erro.error}"
        except ValueError:
            return "O Ollama retornou uma resposta inválida. Tente novamente."

        mensagem = resposta.message
        # Preserva a resposta inteira, inclusive as chamadas, no histórico.
        mensagens.append(mensagem)

        if not mensagem.tool_calls:
            return (mensagem.content or "").strip() or "O modelo não apresentou uma resposta."

        # Uma nova chamada ao modelo é necessária para interpretar os resultados.
        if rodada == MAX_RODADAS:
            break

        for chamada in mensagem.tool_calls:
            nome = chamada.function.name
            argumentos = chamada.function.arguments
            resultado = executar_ferramenta(nome, argumentos)

            if ao_executar_ferramenta is not None:
                ao_executar_ferramenta(nome, argumentos, resultado)

            # A mensagem de ferramenta devolve o resultado ao modelo na próxima rodada.
            mensagens.append({
                "role": "tool",
                "tool_name": nome,
                "content": json.dumps(resultado, ensure_ascii=False),
            })

    return (
        "A investigação atingiu o limite de cinco rodadas. "
        "Não foi possível concluir o diagnóstico. Recomendo acionar o suporte."
    )
