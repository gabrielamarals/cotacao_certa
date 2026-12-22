import json
from unittest.mock import Mock

import pytest
from httpx import ReadTimeout
from ollama import ChatResponse, ResponseError

from agent import MAX_RODADAS, MODELO, responder_solicitacao


def resposta_modelo(texto="", chamadas=()):
    return ChatResponse(message={
        "role": "assistant",
        "content": texto,
        "tool_calls": [
            {"function": {"name": nome, "arguments": argumentos}}
            for nome, argumentos in chamadas
        ],
    })


class ClienteFalso:
    """Simula o formato real do SDK e registra cada requisição."""

    def __init__(self, respostas):
        self.respostas = iter(respostas)
        self.requisicoes = []

    def chat(self, **requisicao):
        # Copia o histórico para preservar o que o modelo recebeu nesta rodada.
        requisicao["messages"] = list(requisicao["messages"])
        self.requisicoes.append(requisicao)
        resposta = next(self.respostas)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


def test_resposta_direta():
    cliente = ClienteFalso([resposta_modelo("Como posso ajudar?")])

    assert responder_solicitacao("Olá", cliente) == "Como posso ajudar?"
    assert len(cliente.requisicoes) == 1

    requisicao = cliente.requisicoes[0]
    assert requisicao["model"] == MODELO
    assert requisicao["stream"] is False
    assert {funcao.__name__ for funcao in requisicao["tools"]} == {
        "consultar_status_servico",
        "buscar_chamados_abertos",
    }


def test_modelo_pode_investigar_em_rodadas_sucessivas():
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[
            ("consultar_status_servico", {"servico": "vpn"}),
        ]),
        resposta_modelo(chamadas=[
            ("buscar_chamados_abertos", {"servico": "vpn"}),
        ]),
        resposta_modelo("A VPN está instável e há três chamados abertos."),
    ])
    registrar = Mock()

    resposta = responder_solicitacao("Minha VPN caiu", cliente, registrar)

    assert resposta == "A VPN está instável e há três chamados abertos."
    assert len(cliente.requisicoes) == 3
    primeira_consulta = cliente.requisicoes[1]["messages"]
    assert primeira_consulta[-2].tool_calls[0].function.name == "consultar_status_servico"
    assert primeira_consulta[-1]["role"] == "tool"
    assert primeira_consulta[-1]["tool_name"] == "consultar_status_servico"
    assert json.loads(primeira_consulta[-1]["content"])["status"] == "instavel"

    segunda_consulta = cliente.requisicoes[2]["messages"]
    assert segunda_consulta[-1]["tool_name"] == "buscar_chamados_abertos"
    assert len(json.loads(segunda_consulta[-1]["content"])["chamados"]) == 3
    assert primeira_consulta == segunda_consulta[:-2]
    assert registrar.call_count == 2
    assert registrar.call_args_list[0].args[0] == "consultar_status_servico"


def test_varias_ferramentas_na_mesma_rodada():
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[
            ("consultar_status_servico", {"servico": "erp"}),
            ("buscar_chamados_abertos", {"servico": "erp"}),
        ]),
        resposta_modelo("O ERP está operacional e sem chamados abertos."),
    ])

    assert "operacional" in responder_solicitacao("O ERP está fora?", cliente)
    mensagens = cliente.requisicoes[1]["messages"]
    assert [mensagem["role"] for mensagem in mensagens[-2:]] == ["tool", "tool"]
    assert json.loads(mensagens[-2]["content"])["status"] == "operacional"
    assert json.loads(mensagens[-1]["content"])["chamados"] == []


@pytest.mark.parametrize(
    ("nome", "argumentos"),
    [
        ("apagar_chamado", {"servico": "vpn"}),
        ("buscar_chamados_abertos", {"servico": 12}),
        ("consultar_status_servico", {"servico": "impressora"}),
    ],
)
def test_erro_da_ferramenta_volta_ao_modelo(nome, argumentos):
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[(nome, argumentos)]),
        resposta_modelo("Preciso de mais informações."),
    ])

    assert responder_solicitacao("Preciso de ajuda", cliente) == "Preciso de mais informações."
    mensagem = cliente.requisicoes[1]["messages"][-1]
    assert mensagem["role"] == "tool"
    assert mensagem["tool_name"] == nome
    assert json.loads(mensagem["content"])["ok"] is False


def test_limite_de_cinco_rodadas():
    repeticao = resposta_modelo(chamadas=[
        ("consultar_status_servico", {"servico": "vpn"}),
    ])
    cliente = ClienteFalso([repeticao] * MAX_RODADAS)
    registrar = Mock()

    resposta = responder_solicitacao("VPN caiu", cliente, registrar)

    assert "limite de cinco rodadas" in resposta
    assert len(cliente.requisicoes) == 5
    assert registrar.call_count == 4


def test_resposta_final_na_quinta_rodada():
    repeticao = resposta_modelo(chamadas=[
        ("consultar_status_servico", {"servico": "vpn"}),
    ])
    cliente = ClienteFalso([repeticao] * 4 + [resposta_modelo("VPN instável.")])

    assert responder_solicitacao("VPN caiu", cliente) == "VPN instável."
    assert len(cliente.requisicoes) == 5


@pytest.mark.parametrize(
    ("erro", "trecho"),
    [
        (ConnectionError("offline"), "conectar ao Ollama"),
        (ReadTimeout("timeout"), "demorou demais"),
        (ResponseError("model not found", 404), "não foi encontrado"),
        (ResponseError("server error", 500), "retornou um erro"),
        (ValueError("invalid response"), "resposta inválida"),
    ],
)
def test_trata_erros_do_ollama(erro, trecho):
    cliente = ClienteFalso([erro])

    assert trecho in responder_solicitacao("Minha VPN caiu", cliente)


def test_resposta_vazia():
    cliente = ClienteFalso([resposta_modelo()])

    assert "não apresentou uma resposta" in responder_solicitacao("Olá", cliente)


def test_solicitacao_vazia():
    cliente = ClienteFalso([])

    assert "Descreva o problema" in responder_solicitacao("  ", cliente)
    assert cliente.requisicoes == []
