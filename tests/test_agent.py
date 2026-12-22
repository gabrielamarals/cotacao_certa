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
    assert {esquema["function"]["name"] for esquema in requisicao["tools"]} == {
        "consultar_status_servico",
        "buscar_chamados_abertos",
        "consultar_chamado",
        "buscar_documentacao",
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

def test_agente_envia_proposta_confirmada_ao_modelo(banco):
    from autorizacao import ContextoUsuario
    from tools import ExecutorFerramentas

    confirmar = Mock(return_value=True)
    executor = ExecutorFerramentas(banco, ContextoUsuario("operador", "operador_n1"), confirmar)
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[("criar_chamado", {
            "servico": "erp", "prioridade": "media", "resumo": "Falha no ERP",
            "tipo": "falha_acesso", "escopo": "geral",
        })]),
        resposta_modelo("Chamado CH-1007 criado."),
    ])

    resposta = responder_solicitacao("Abra um chamado para o ERP", cliente, executor=executor)

    assert resposta == "Chamado CH-1007 criado."
    confirmar.assert_called_once()
    ferramentas = {esquema["function"]["name"] for esquema in cliente.requisicoes[0]["tools"]}
    assert "criar_chamado" in ferramentas
    resultado = json.loads(cliente.requisicoes[1]["messages"][-1]["content"])
    assert resultado["chamado"]["id"] == "CH-1007"


def test_modelo_nao_pode_invocar_escrita_com_perfil_consulta(banco):
    from autorizacao import ContextoUsuario
    from tools import ExecutorFerramentas

    confirmar = Mock(return_value=True)
    executor = ExecutorFerramentas(banco, ContextoUsuario("leitor", "consulta"), confirmar)
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[("criar_chamado", {
            "servico": "erp", "prioridade": "media", "resumo": "Falha no ERP",
            "tipo": "falha_acesso", "escopo": "geral",
        })]),
        resposta_modelo("Operação não permitida."),
    ])

    assert responder_solicitacao("Abra um chamado", cliente, executor=executor) == "Operação não permitida."
    resultado = json.loads(cliente.requisicoes[1]["messages"][-1]["content"])
    assert resultado["codigo"] == "sem_permissao"
    confirmar.assert_not_called()


def test_historico_permite_esclarecer_servico_ambiguo(banco):
    from tools import ExecutorFerramentas

    executor = ExecutorFerramentas(banco)
    historico = []
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[("consultar_status_servico", {"servico": "rede"})]),
        resposta_modelo("Qual serviço: internet ou VPN?"),
        resposta_modelo(chamadas=[("consultar_status_servico", {"servico": "vpn"})]),
        resposta_modelo("A VPN está instável."),
    ])

    responder_solicitacao("A rede caiu", cliente, executor=executor, historico=historico)
    resposta = responder_solicitacao("VPN", cliente, executor=executor, historico=historico)

    assert resposta == "A VPN está instável."
    mensagens = cliente.requisicoes[2]["messages"]
    assert mensagens[1]["content"] == "A rede caiu"
    assert mensagens[-1]["content"] == "VPN"
    assert mensagens[-2].content == "Qual serviço: internet ou VPN?"


def test_limite_nao_deixa_chamada_sem_resultado_no_historico(banco):
    from tools import ExecutorFerramentas

    historico = []
    repeticao = resposta_modelo(chamadas=[("consultar_status_servico", {"servico": "vpn"})])
    cliente = ClienteFalso([repeticao] * MAX_RODADAS)

    responder_solicitacao("VPN caiu", cliente, executor=ExecutorFerramentas(banco), historico=historico)

    assert historico[-1]["role"] == "assistant"
    assert "limite de cinco rodadas" in historico[-1]["content"]
    assert historico[-2]["role"] == "tool"

def test_agente_combina_status_chamados_e_documentacao(base_indexada, provedor_falso):
    from tools import ExecutorFerramentas

    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)
    cliente = ClienteFalso([
        resposta_modelo(chamadas=[
            ("consultar_status_servico", {"servico": "vpn"}),
            ("buscar_chamados_abertos", {"servico": "vpn"}),
            ("buscar_documentacao", {"consulta": "acesso remoto instável"}),
        ]),
        resposta_modelo("A VPN está instável. Consulte o CH-1002 e tente uma nova conexão [KB-VPN#001]."),
    ])

    resposta = responder_solicitacao("Minha VPN cai", cliente, executor=executor)

    assert "CH-1002" in resposta
    assert "Fontes recuperadas" in resposta
    assert "[KB-VPN#001]" in resposta
    assert "conhecimento/vpn.md" in resposta
    assert "KB-ERP" not in resposta
    mensagens = cliente.requisicoes[1]["messages"]
    assert [mensagem["tool_name"] for mensagem in mensagens[-3:]] == [
        "consultar_status_servico", "buscar_chamados_abertos", "buscar_documentacao",
    ]


def test_agente_informa_evidencia_insuficiente_e_preserva_status(base_indexada, provedor_falso):
    from tools import ExecutorFerramentas

    cliente = ClienteFalso([
        resposta_modelo(chamadas=[
            ("consultar_status_servico", {"servico": "vpn"}),
            ("buscar_documentacao", {"consulta": "impressora quebrada"}),
        ]),
        resposta_modelo("Execute um procedimento que não está documentado."),
    ])
    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)

    resposta = responder_solicitacao("Minha VPN e a impressora", cliente, executor=executor)

    assert "instavel" in resposta
    assert "Não há evidências técnicas suficientes" in resposta
    assert "Execute um procedimento" not in resposta
    assert "Fontes recuperadas" not in resposta


def test_agente_rejeita_referencia_que_nao_foi_recuperada(base_indexada, provedor_falso):
    from tools import ExecutorFerramentas

    cliente = ClienteFalso([
        resposta_modelo(chamadas=[("buscar_documentacao", {"consulta": "acesso remoto instável"})]),
        resposta_modelo("Desative a proteção conforme [KB-ERP#099]."),
    ])
    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)
    historico = []

    resposta = responder_solicitacao("Minha VPN caiu", cliente, executor=executor, historico=historico)

    assert "KB-ERP#099" not in resposta
    assert "Desative a proteção" not in resposta
    assert "Não foi possível validar as referências" in resposta
    assert "KB-VPN#001" in resposta
    assert historico[-1]["content"] == resposta


def test_referencia_de_solicitacao_anterior_precisa_ser_recuperada_novamente(base_indexada, provedor_falso):
    from tools import ExecutorFerramentas

    cliente = ClienteFalso([
        resposta_modelo(chamadas=[("buscar_documentacao", {"consulta": "acesso remoto instável"})]),
        resposta_modelo("Consulte [KB-VPN#001]."),
        resposta_modelo("Siga o mesmo procedimento [KB-VPN#001] para o ERP."),
    ])
    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)
    historico = []

    responder_solicitacao("VPN caiu", cliente, executor=executor, historico=historico)
    resposta = responder_solicitacao("E o ERP?", cliente, executor=executor, historico=historico)

    assert "Não foi possível validar" in resposta
    assert "KB-VPN#001" not in resposta
    assert "Fontes recuperadas" not in resposta
