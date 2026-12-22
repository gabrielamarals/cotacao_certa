import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from autorizacao import ContextoUsuario
from database import BancoDados
from tools import ExecutorFerramentas


DADOS_ERP = {
    "servico": "ERP", "prioridade": "média", "resumo": "Falha de acesso ao sistema ERP",
    "tipo": "falha_acesso", "escopo": "geral",
}


def operador(banco, confirmar=None):
    return ExecutorFerramentas(banco, ContextoUsuario("operador-teste", "operador_n1"), confirmar)


def contar(banco, tabela):
    with banco.transacao() as conexao:
        return conexao.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def eventos(banco):
    with banco.transacao() as conexao:
        return [dict(linha) for linha in conexao.execute("SELECT * FROM auditoria ORDER BY id")]


def test_consulta_chamado_com_status_e_observacoes(banco):
    executor = operador(banco)
    resultado = executor.executar("consultar_chamado", {"id_chamado": " ch-1004 "})

    assert resultado["chamado"]["id"] == "CH-1004"
    assert resultado["chamado"]["status"] == "resolvido"
    assert resultado["chamado"]["observacoes"] == []


@pytest.mark.parametrize("entrada, esperado", [
    ("ACESSO REMOTO", "vpn"),
    ("Correio Eletrônico", "email"),
    ("e-mail corporativo", "email"),
    ("sistema de gestão", "erp"),
])
def test_aliases_normalizados(banco, entrada, esperado):
    resultado = operador(banco).executar("consultar_status_servico", {"servico": entrada})

    assert resultado["ok"]
    assert resultado["servico"] == esperado


def test_servico_ambiguo_oferece_candidatos_e_impede_escrita(banco):
    confirmar = Mock(return_value=True)
    executor = operador(banco, confirmar)
    resultado = executor.executar("consultar_status_servico", {"servico": "rede"})

    assert resultado["codigo"] == "servico_ambiguo"
    assert set(resultado["candidatos"]) == {"vpn", "internet"}
    resultado = executor.executar("criar_chamado", {**DADOS_ERP, "servico": "rede"})
    assert resultado["codigo"] == "servico_ambiguo"
    confirmar.assert_not_called()
    assert contar(banco, "chamados") == 6


def test_perfil_consulta_restringe_esquemas_e_execucao(banco):
    confirmar = Mock(return_value=True)
    executor = ExecutorFerramentas(banco, ContextoUsuario("leitor", "consulta"), confirmar)
    esquemas = {esquema["function"]["name"] for esquema in executor.esquemas_disponiveis()}

    assert esquemas == {"consultar_status_servico", "buscar_chamados_abertos", "consultar_chamado", "buscar_documentacao"}
    for nome, dados in (
        ("criar_chamado", DADOS_ERP),
        ("adicionar_observacao", {"id_chamado": "CH-1001", "texto": "Teste"}),
    ):
        assert executor.executar(nome, dados)["codigo"] == "sem_permissao"
    confirmar.assert_not_called()
    assert contar(banco, "chamados") == 6
    assert contar(banco, "observacoes") == 0
    assert eventos(banco)[-1]["codigo_resultado"] == "sem_permissao"


def test_perfil_desconhecido_eh_recusado(banco):
    executor = ExecutorFerramentas(banco, ContextoUsuario("leitor", "administrador"))

    assert executor.esquemas_disponiveis() == []
    assert executor.executar("consultar_status_servico", {"servico": "vpn"})["codigo"] == "sem_permissao"


@pytest.mark.parametrize("dados", [
    {**DADOS_ERP, "confirmado": True},
    {**DADOS_ERP, "perfil": "operador_n1"},
    {**DADOS_ERP, "resumo": ""},
    {**DADOS_ERP, "resumo": "x" * 501},
    {**DADOS_ERP, "resumo": "texto\x1b[2J"},
    {**DADOS_ERP, "servico": "vpn\x00"},
    {**DADOS_ERP, "servico": "\ud800"},
    {**DADOS_ERP, "prioridade": "critica"},
    {**DADOS_ERP, "tipo": "nao_cadastrado"},
    {**DADOS_ERP, "escopo": "setor"},
    {**DADOS_ERP, "servico": "impressora"},
    {**DADOS_ERP, "servico": 5},
    {campo: valor for campo, valor in DADOS_ERP.items() if campo != "resumo"},
])
def test_validacao_bloqueia_argumentos_antes_da_confirmacao(banco, dados):
    confirmar = Mock(return_value=True)

    resultado = operador(banco, confirmar).executar("criar_chamado", dados)

    assert resultado["ok"] is False
    confirmar.assert_not_called()
    assert contar(banco, "chamados") == 6


@pytest.mark.parametrize("resposta", [False, None, "sim", 1])
def test_confirmacao_precisa_ser_explicita_e_booleana(banco, resposta):
    executor = operador(banco, Mock(return_value=resposta))

    assert executor.executar("criar_chamado", DADOS_ERP)["codigo"] == "cancelado"
    assert contar(banco, "chamados") == 6
    assert eventos(banco)[-1]["evento"] == "cancelada"


def test_ausencia_de_confirmacao_recusa_escrita(banco):
    assert operador(banco).executar("criar_chamado", DADOS_ERP)["codigo"] == "cancelado"
    assert contar(banco, "chamados") == 6


def test_cancelamento_nao_reapresenta_mesma_proposta_na_solicitacao(banco):
    confirmar = Mock(return_value=False)
    executor = operador(banco, confirmar)

    executor.executar("criar_chamado", DADOS_ERP, "pedido")
    executor.executar("criar_chamado", DADOS_ERP, "pedido")

    confirmar.assert_called_once()
    assert contar(banco, "chamados") == 6


def test_criar_chamado_confirmado_persiste_apos_reabrir_banco(banco):
    def confirmar(proposta):
        assert contar(banco, "chamados") == 6
        assert dict(proposta.preparacao.argumentos)["servico"] == "erp"
        assert dict(proposta.preparacao.argumentos)["prioridade"] == "media"
        assert proposta.preparacao.relacionados == ()
        return True

    resultado = operador(banco, confirmar).executar("criar_chamado", DADOS_ERP)
    assert resultado["chamado"]["id"] == "CH-1007"
    reaberto = operador(BancoDados(banco.caminho))
    salvo = reaberto.executar("consultar_chamado", {"id_chamado": "CH-1007"})
    assert salvo["chamado"] == resultado["chamado"]
    assert contar(banco, "chamados") == 7


def test_duplicidade_usa_servico_tipo_e_escopo(banco):
    confirmar = Mock(return_value=True)
    executor = operador(banco, confirmar)
    dados = {**DADOS_ERP, "servico": "acesso remoto", "resumo": "VPN caiu",
             "tipo": "falha acesso", "escopo": "GERAL"}

    resultado = executor.executar("criar_chamado", dados)

    assert resultado["codigo"] == "chamado_duplicado"
    assert resultado["chamado"]["id"] == "CH-1001"
    confirmar.assert_not_called()


def test_resumo_igual_bloqueia_troca_de_tipo(banco):
    executor = operador(banco, lambda proposta: True)
    executor.executar("criar_chamado", DADOS_ERP)
    resultado = executor.executar("criar_chamado", {
        **DADOS_ERP, "tipo": "outro", "resumo": "  FALHA de acesso ao sistema ERP! ",
    })
    assert resultado["codigo"] == "chamado_duplicado"
    assert contar(banco, "chamados") == 7


def test_incidente_distinto_apresenta_chamados_do_servico(banco):
    confirmar = Mock(return_value=True)
    executor = operador(banco, confirmar)

    resultado = executor.executar("criar_chamado", {
        **DADOS_ERP, "servico": "vpn", "tipo": "intermitencia",
        "escopo": "Setor: Recursos Humanos", "resumo": "Quedas de VPN no RH",
    })

    assert resultado["ok"]
    assert resultado["chamado"]["escopo"] == "setor:recursos-humanos"
    proposta = confirmar.call_args.args[0]
    assert {chamado.id for chamado in proposta.preparacao.relacionados} == {
        "CH-1001", "CH-1002", "CH-1003",
    }


def test_chamado_resolvido_nao_impede_novo_incidente(banco):
    executor = operador(banco, lambda proposta: True)
    resultado = executor.executar("criar_chamado", {
        **DADOS_ERP, "servico": "vpn", "tipo": "configuracao",
        "escopo": "individual", "resumo": "Novo erro de configuração",
    })

    assert resultado["ok"]
    assert resultado["chamado"]["id"] == "CH-1007"


def test_observacao_confirmada_mantem_status_do_chamado(banco):
    executor = operador(banco, lambda proposta: True)
    dados = {"id_chamado": "ch-1002", "texto": "O problema ocorre às 10h."}

    resultado = executor.executar("adicionar_observacao", dados, "pedido")
    chamado = executor.executar("consultar_chamado", {"id_chamado": "CH-1002"})["chamado"]

    assert resultado["ok"]
    assert chamado["status"] == "em_atendimento"
    assert chamado["observacoes"][0]["texto"] == dados["texto"]
    assert chamado["observacoes"][0]["autor"] == "operador-teste"
    assert executor.executar("adicionar_observacao", dados, "pedido")["codigo"] == "observacao_duplicada"
    assert contar(banco, "observacoes") == 1


@pytest.mark.parametrize("dados", [
    {"id_chamado": "CH-9999", "texto": "Teste"},
    {"id_chamado": "'; DROP TABLE chamados; --", "texto": "Teste"},
    {"id_chamado": "CH-1001", "texto": " "},
])
def test_observacao_invalida_nao_pede_confirmacao(banco, dados):
    confirmar = Mock(return_value=True)
    resultado = operador(banco, confirmar).executar("adicionar_observacao", dados)

    assert resultado["ok"] is False
    confirmar.assert_not_called()
    assert contar(banco, "observacoes") == 0


def test_observacao_cancelada_nao_eh_gravada(banco):
    resultado = operador(banco, lambda proposta: False).executar(
        "adicionar_observacao", {"id_chamado": "CH-1001", "texto": "Teste"},
    )
    assert resultado["codigo"] == "cancelado"
    assert contar(banco, "observacoes") == 0


def test_duas_confirmacoes_concorrentes_criam_apenas_um_chamado(banco):
    barreira = Barrier(2)

    def confirmar(proposta):
        barreira.wait(timeout=10)
        return True

    executores = [operador(banco, confirmar), operador(banco, confirmar)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        tarefas = [pool.submit(executor.executar, "criar_chamado", DADOS_ERP) for executor in executores]
        resultados = [tarefa.result(timeout=15) for tarefa in tarefas]

    assert sum(resultado["ok"] for resultado in resultados) == 1
    assert {resultado.get("codigo") for resultado in resultados if not resultado["ok"]} == {"chamado_duplicado"}
    assert contar(banco, "chamados") == 7


def test_proposta_desatualizada_exige_nova_aprovacao(banco):
    def confirmar(proposta):
        outro = operador(banco, lambda proposta: True)
        assert outro.executar("criar_chamado", {
            **DADOS_ERP, "tipo": "configuracao", "resumo": "Outro incidente no ERP",
        })["ok"]
        return True

    resultado = operador(banco, confirmar).executar("criar_chamado", DADOS_ERP)

    assert resultado["codigo"] == "proposta_desatualizada"
    assert contar(banco, "chamados") == 7


def test_erro_de_auditoria_desfaz_escrita(banco):
    with banco.transacao(escrita=True) as conexao:
        conexao.execute(
            """
            CREATE TRIGGER falhar_auditoria BEFORE INSERT ON auditoria
            WHEN NEW.evento = 'sucesso' AND NEW.ferramenta = 'criar_chamado'
            BEGIN SELECT RAISE(ABORT, 'falha simulada'); END
            """
        )

    resultado = operador(banco, lambda proposta: True).executar("criar_chamado", DADOS_ERP)

    assert resultado["ok"] is False
    assert contar(banco, "chamados") == 6
    assert eventos(banco)[-1]["evento"] == "recusada"


def test_auditoria_registra_autor_confirmacao_resultado_e_id(banco):
    executor = operador(banco, lambda proposta: True)
    executor.executar("criar_chamado", DADOS_ERP, "solicitacao-1")
    executor.executar("apagar_chamado", {"id_chamado": "CH-1001"}, "solicitacao-1")
    registros = eventos(banco)

    assert [r["evento"] for r in registros[:4]] == ["solicitada", "proposta", "confirmada", "sucesso"]
    assert len({r["execucao_id"] for r in registros[:4]}) == 1
    assert {r["solicitacao_id"] for r in registros} == {"solicitacao-1"}
    assert registros[3]["chamado_id"] == "CH-1007"
    assert registros[3]["usuario"] == "operador-teste"
    assert registros[3]["perfil"] == "operador_n1"
    assert "sha256" in json.loads(registros[3]["argumentos"])["resumo"]
    assert DADOS_ERP["resumo"] not in registros[3]["argumentos"]
    assert registros[-1]["codigo_resultado"] == "ferramenta_desconhecida"
