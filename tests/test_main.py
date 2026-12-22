import pytest

from autorizacao import ContextoUsuario
from main import solicitar_confirmacao
from tools import ExecutorFerramentas


@pytest.mark.parametrize(("entrada", "aprovado"), [
    ("s", True), (" SIM ", True), ("n", False), ("", False), ("confirmado", False),
])
def test_confirmacao_terminal_exige_resposta_explicita(banco, monkeypatch, capsys, entrada, aprovado):
    monkeypatch.setattr("builtins.input", lambda pergunta: entrada)
    executor = ExecutorFerramentas(
        banco, ContextoUsuario("operador", "operador_n1"), solicitar_confirmacao,
    )
    resultado = executor.executar("criar_chamado", {
        "servico": "vpn", "prioridade": "media", "resumo": "Falha na unidade comercial",
        "tipo": "falha_acesso", "escopo": "setor:comercial",
    })

    assert resultado["ok"] is aprovado
    saida = capsys.readouterr().out
    assert "OPERAÇÃO PENDENTE" in saida
    assert "CH-1001" in saida
    assert "incidente distinto" in saida


@pytest.mark.parametrize("erro", [EOFError, KeyboardInterrupt])
def test_interrupcao_da_confirmacao_cancela_operacao(banco, erro):
    def interromper(proposta):
        raise erro

    executor = ExecutorFerramentas(banco, ContextoUsuario("operador", "operador_n1"), interromper)
    resultado = executor.executar("adicionar_observacao", {"id_chamado": "CH-1001", "texto": "Teste"})

    assert resultado["codigo"] == "cancelado"
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM observacoes").fetchone()[0] == 0
