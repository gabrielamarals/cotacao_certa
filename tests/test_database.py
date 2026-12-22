import sqlite3

import pytest

from data import CHAMADOS, SERVICOS
from database import BancoDados


def test_migracao_preserva_os_dados_e_ids(banco):
    banco.inicializar()
    with banco.transacao() as conexao:
        servicos = {
            linha["nome"]: {"status": linha["status"], "detalhes": linha["detalhes"]}
            for linha in conexao.execute("SELECT * FROM servicos")
        }
        chamados = [
            {
                "id": f"CH-{linha['id']}", "servico": linha["servico"],
                "status": linha["status"], "prioridade": linha["prioridade"],
                "resumo": linha["resumo"],
            }
            for linha in conexao.execute("SELECT * FROM chamados ORDER BY id")
        ]
        assert servicos == SERVICOS
        assert chamados == CHAMADOS
        assert conexao.execute("SELECT COUNT(*) FROM aliases_servicos").fetchone()[0] > 4


def test_reinicializacao_preserva_alteracoes_persistidas(banco):
    with banco.transacao(escrita=True) as conexao:
        conexao.execute("UPDATE servicos SET status='operacional' WHERE nome='vpn'")
    reaberto = BancoDados(banco.caminho)
    reaberto.inicializar()
    with reaberto.transacao() as conexao:
        assert conexao.execute("SELECT status FROM servicos WHERE nome='vpn'").fetchone()[0] == "operacional"
        assert conexao.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 6


def test_transacao_desfaz_operacoes_se_houver_erro(banco):
    with pytest.raises(RuntimeError):
        with banco.transacao(escrita=True) as conexao:
            conexao.execute("UPDATE servicos SET status='operacional' WHERE nome='vpn'")
            raise RuntimeError("falha simulada")
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT status FROM servicos WHERE nome='vpn'").fetchone()[0] == "instavel"


def test_chave_estrangeira_rejeita_servico_inexistente(banco):
    with pytest.raises(sqlite3.IntegrityError):
        with banco.transacao(escrita=True) as conexao:
            conexao.execute(
                "INSERT INTO aliases_servicos (alias, servico) VALUES (?, ?)",
                ("impressora", "impressora"),
            )


def test_indice_unico_rejeita_incidente_ativo_duplicado(banco):
    with pytest.raises(sqlite3.IntegrityError):
        with banco.transacao(escrita=True) as conexao:
            conexao.execute(
                """
                INSERT INTO chamados (
                    servico, status, prioridade, resumo, resumo_normalizado, tipo, escopo
                ) VALUES ('vpn', 'aberto', 'alta', 'Novo texto', 'novo texto', 'falha_acesso', 'geral')
                """
            )
