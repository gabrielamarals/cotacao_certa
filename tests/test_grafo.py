"""Nós e retomadas reais em SQLite, com modelos e infraestrutura substituídos."""

from datetime import datetime, timedelta, timezone
import subprocess
import sys
from textwrap import dedent
from unittest.mock import Mock

import pytest
from langgraph.runtime import Runtime
from ollama import ChatResponse

import grafo
from autorizacao import ContextoUsuario
from database import BancoDados, SCHEMA_INVESTIGACAO, SCHEMA_RAG
from escritas import EscritasDuraveis
from estado_grafo import ContextoGrafo
from infraestrutura_real import InfraestruturaReal
from sessoes import ErroSessao, SessaoGrafo
from simulador import InfraestruturaSimulada
from tools import ExecutorFerramentas


DADOS_ERP = {"servico": "erp", "prioridade": "media", "resumo": "Erro de acesso no ERP",
             "tipo": "falha_acesso", "escopo": "geral"}
OBSERVACAO = {"id_chamado": "CH-1001", "texto": "A falha voltou esta manhã."}


def mensagem(texto="", chamada=None):
    chamadas = [{"function": {"name": chamada[0], "arguments": chamada[1]}}] if chamada else []
    return ChatResponse(message={"role": "assistant", "content": texto, "tool_calls": chamadas})


class Cliente:
    def __init__(self, *respostas):
        self.respostas = iter(respostas)
        self.requisicoes = []

    def chat(self, **kwargs):
        self.requisicoes.append(kwargs)
        resposta = next(self.respostas)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


def contexto(banco, cliente=None, usuario="gabriel", perfil="operador_n1", callback=None):
    return ContextoGrafo(ExecutorFerramentas(banco, ContextoUsuario(usuario, perfil)), None, cliente, callback)


def quantos(banco, tabela):
    with banco.transacao() as conexao:
        return conexao.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def linha_operacao(banco):
    with banco.transacao() as conexao:
        return dict(conexao.execute("SELECT * FROM operacoes_escrita").fetchone())


@pytest.mark.parametrize("rota,nome,destino", [
    ("n1", "consultar_chamado", "executar_leitura"),
    ("n1", "buscar_documentacao", "recuperar_rag"),
    ("n1", "criar_chamado", "preparar_escrita"),
    ("n2", "criar_chamado", "executar_leitura"),
])
def test_no_despachar(rota, nome, destino):
    assert grafo.despachar({"rota": rota, "pendentes": [{"nome": nome}]})["proximo"] == destino


def test_no_rotear_modo_explicito_sem_modelo(banco):
    cliente = Cliente()
    resultado = grafo.rotear({"modo": "n1", "historico": [], "relato": "VPN caiu"}, Runtime(context=contexto(banco, cliente)))
    assert resultado["proximo"] == "suporte_n1"
    assert resultado["mensagens"][-1]["content"] == "VPN caiu"
    assert cliente.requisicoes == []


def test_no_validar_evidencias_abre_nova_consulta(banco):
    executor = ExecutorFerramentas(banco, simulador=InfraestruturaSimulada.carregar("CEN-014"))
    estado = {"rota": "n2", "pendentes": [], "sintetizado": False, "prazo": float("inf"),
              "chamadas_usadas": 0, "observacoes": {}, "fontes": {}, "alvos": ["erp"], "chamadas": [],
              "relato": "ERP com falha"}
    resultado = grafo.validar_evidencias(estado, Runtime(context=ContextoGrafo(None, executor)))
    assert resultado["proximo"] == "despachar"
    assert resultado["pendentes"] == [{"nome": "consultar_status_servico", "argumentos": {"servico": "erp"}, "origem": "cobertura_evidencias"}]


def test_no_revalida_observacao_antiga_uma_vez(banco):
    executor = ExecutorFerramentas(banco, infraestrutura_real=InfraestruturaReal())
    horario = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
    estado = {"observacoes": {"STS-LIVE-ERP": {"tipo": "status", "servico": "erp", "horario": horario}}, "chamadas": []}
    chamada = grafo.revalidacao_real(estado, executor)
    assert chamada == {"nome": "consultar_status_servico", "argumentos": {"servico": "erp"}, "origem": "revalidacao_evidencias"}
    estado["chamadas"] = [{"ferramenta": chamada["nome"], "argumentos": chamada["argumentos"],
                           "origem": chamada["origem"], "ok": True}]
    assert grafo.revalidacao_real(estado, executor) is None


def test_prazo_n2_revalidado_apos_retorno_tardio_do_modelo(banco, monkeypatch):
    tempos = iter([100.0, 350.0])
    monkeypatch.setattr(grafo, "time", lambda: next(tempos))
    ctx = contexto(banco, Cliente(mensagem("Retorno tardio")))
    with pytest.raises(TimeoutError, match="Orçamento encerrado"):
        grafo._chamar_modelo({"rota": "n2", "prazo": 340.0}, ctx, messages=[])


@pytest.mark.parametrize("nome,dados,tabela,inicial", [("criar_chamado", DADOS_ERP, "chamados", 6),
                                                        ("adicionar_observacao", OBSERVACAO, "observacoes", 0)])
def test_interrupt_duravel_e_idempotencia(banco, nome, dados, tabela, inicial):
    cliente = Cliente(mensagem(chamada=(nome, dados)))
    with SessaoGrafo(contexto(banco, cliente), "n1") as sessao:
        thread = sessao.thread_id
        resultado = sessao.nova_solicitacao("Registre a ocorrência")
        pendencia = sessao.pendencia()
        assert resultado["__interrupt__"] and pendencia["proposta"]["ferramenta"] == nome
        assert quantos(banco, tabela) == inicial
        assert linha_operacao(banco)["estado"] == "pendente"
        with pytest.raises(ErroSessao, match="andamento"):
            sessao.nova_solicitacao("Substitua a proposta")
        with pytest.raises(ErroSessao, match="verdadeira ou falsa"):
            sessao.retomar(pendencia["operacao_id"], "sim")
    # Outra instância abre o arquivo de checkpoints, sem repetir a escolha do modelo.
    cliente_novo = Cliente(mensagem("Registro realizado"))
    ctx = contexto(banco, cliente_novo)
    with SessaoGrafo(ctx, "n1", thread_id=thread) as sessao:
        assert sessao.pendencia() == pendencia
        resultado = sessao.retomar(pendencia["operacao_id"], True)
        assert not sessao.pendencia()
        assert resultado["rodadas"] == 2 and len(cliente_novo.requisicoes) == 1
        assert quantos(banco, tabela) == inicial + 1
        anterior = linha_operacao(banco)
        duraveis = EscritasDuraveis(ctx.n1)
        replay = duraveis.executar(anterior["id"], resultado["solicitacao_id"], thread)
        assert replay["ok"] and replay == resultado["resultados"][-1][1]
        assert quantos(banco, tabela) == inicial + 1
        with pytest.raises(ErroSessao, match="não corresponde"):
            sessao.retomar(pendencia["operacao_id"], True)
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM auditoria WHERE evento='sucesso' AND ferramenta=?", (nome,)).fetchone()[0] == 1


def test_falha_apos_commit_antes_checkpoint_retorna_mesmo_chamado(banco, monkeypatch):
    cliente = Cliente(mensagem(chamada=("criar_chamado", DADOS_ERP)))
    original = grafo._registrar_resultado
    callback = Mock()

    def falhar(estado, ctx, resultado, *args):
        if estado.get("operacao") and resultado.get("ok"):
            raise RuntimeError("Falha simulada após o commit")
        return original(estado, ctx, resultado, *args)

    with SessaoGrafo(contexto(banco, cliente, callback=callback), "n1") as sessao:
        sessao.nova_solicitacao("Abra chamado")
        thread, pendencia = sessao.thread_id, sessao.pendencia()
        monkeypatch.setattr(grafo, "_registrar_resultado", falhar)
        with pytest.raises(RuntimeError, match="após o commit"):
            sessao.retomar(pendencia["operacao_id"], True)
        assert quantos(banco, "chamados") == 7
        assert linha_operacao(banco)["estado"] == "concluida"
        assert callback.call_count == 0
    monkeypatch.setattr(grafo, "_registrar_resultado", original)
    with SessaoGrafo(contexto(banco, Cliente(mensagem("Criado")), callback=callback), "n1", thread_id=thread) as sessao:
        resultado = sessao.continuar()
        assert resultado["resposta"] == "Chamado CH-1007 criado."
        assert resultado["chamadas_usadas"] == 1
    assert callback.call_count == 1 and quantos(banco, "chamados") == 7
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM auditoria WHERE evento='sucesso'").fetchone()[0] == 1


def test_termino_abrupto_do_processo_apos_commit(banco):
    with SessaoGrafo(contexto(banco, Cliente(mensagem(chamada=("adicionar_observacao", OBSERVACAO)))), "n1") as sessao:
        sessao.nova_solicitacao("Registre observação")
        thread = sessao.thread_id
    # O subprocesso tem o mesmo banco temporário e termina sem fechar o saver ou a trava.
    script = dedent("""
        import os, sys, grafo
        from autorizacao import ContextoUsuario
        from database import BancoDados
        from estado_grafo import ContextoGrafo
        from sessoes import SessaoGrafo
        from tools import ExecutorFerramentas
        class SemModelo:
            def chat(self, **kwargs):
                raise AssertionError('Nenhuma chamada ao modelo esperada antes da queda')
        original = grafo._registrar_resultado
        def parar(estado, ctx, resultado, *args):
            if estado.get('operacao') and resultado.get('ok'):
                os._exit(29)
            return original(estado, ctx, resultado, *args)
        grafo._registrar_resultado = parar
        executor = ExecutorFerramentas(BancoDados(sys.argv[1]), ContextoUsuario('gabriel', 'operador_n1'))
        with SessaoGrafo(ContextoGrafo(executor, None, SemModelo()), 'n1', thread_id=sys.argv[2]) as sessao:
            sessao.retomar(sessao.pendencia()['operacao_id'], True)
    """)
    processo = subprocess.run([sys.executable, "-c", script, str(banco.caminho), thread],
                              capture_output=True, text=True, timeout=30)
    assert processo.returncode == 29, processo.stderr
    assert quantos(banco, "observacoes") == 1
    with SessaoGrafo(contexto(banco, Cliente(mensagem("Registrada"))), "n1", thread_id=thread) as sessao:
        resultado = sessao.continuar()
        assert "Observação registrada no chamado CH-1001" in resultado["resposta"]
        assert quantos(banco, "observacoes") == 1
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM auditoria WHERE evento='sucesso'").fetchone()[0] == 1


def test_mesma_proposta_com_alias_reutiliza_resultado(banco):
    repetida = {**DADOS_ERP, "servico": "sistema de gestão", "prioridade": "MEDIA"}
    cliente = Cliente(mensagem(chamada=("criar_chamado", DADOS_ERP)),
                      mensagem(chamada=("criar_chamado", repetida)), mensagem("Finalizado"))
    with SessaoGrafo(contexto(banco, cliente), "n1") as sessao:
        sessao.nova_solicitacao("Abra chamado")
        resultado = sessao.retomar(sessao.pendencia()["operacao_id"], True)
        assert not sessao.pendencia()
        assert resultado["resultados"][0][1] == resultado["resultados"][1][1]
    assert quantos(banco, "operacoes_escrita") == 1 and quantos(banco, "chamados") == 7


@pytest.mark.parametrize("aprovado,perfil", [(False, "operador_n1"), (True, "consulta")])
def test_recusa_e_permissao_revalidada_apos_reinicio(banco, aprovado, perfil):
    with SessaoGrafo(contexto(banco, Cliente(mensagem(chamada=("criar_chamado", DADOS_ERP)))), "n1") as sessao:
        sessao.nova_solicitacao("Abra chamado")
        thread, pendencia = sessao.thread_id, sessao.pendencia()
    with SessaoGrafo(contexto(banco, Cliente(mensagem("Chamado CH-1007 criado.")), perfil=perfil), "n1", thread_id=thread) as sessao:
        resultado = sessao.retomar(pendencia["operacao_id"], aprovado)
        assert resultado["resultados"][-1][1]["ok"] is False
        assert "criado" not in resultado["resposta"]
    assert quantos(banco, "chamados") == 6
    assert linha_operacao(banco)["estado"] == ("recusada" if perfil == "consulta" else "cancelada")


def test_isolamento_das_threads_e_historico_reaberto(banco):
    with SessaoGrafo(contexto(banco, Cliente(mensagem("Primeiro atendimento"))), "n1") as primeira:
        primeira.nova_solicitacao("Minha VPN caiu")
        thread = primeira.thread_id
    cliente = Cliente(mensagem("Continuação"))
    with SessaoGrafo(contexto(banco, cliente), "n1", thread_id=thread) as primeira:
        primeira.nova_solicitacao("Continua instável")
        assert any(m["content"] == "Minha VPN caiu" for m in cliente.requisicoes[0]["messages"])
    cliente_novo = Cliente(mensagem("Outra sessão"))
    with SessaoGrafo(contexto(banco, cliente_novo), "n1") as segunda:
        segunda.nova_solicitacao("ERP com erro")
        assert len(cliente_novo.requisicoes[0]["messages"]) == 2
        assert segunda.thread_id != thread
        with pytest.raises(ErroSessao):
            segunda.retomar("operacao-de-outra-thread", True)
    with pytest.raises(ErroSessao, match="outro usuário"):
        SessaoGrafo(contexto(banco, usuario="outro"), "n1", thread_id=thread)


def test_lock_impede_processos_concorrentes_na_mesma_thread(banco):
    ctx = contexto(banco, Cliente(mensagem("OK")))
    with SessaoGrafo(ctx, "n1") as primeira, SessaoGrafo(ctx, "n1", thread_id=primeira.thread_id) as segunda:
        with primeira.lock, pytest.raises(ErroSessao, match="outro processo"):
            segunda.nova_solicitacao("Mesmo atendimento")


def test_contador_duravel_reserva_rodadas_mesmo_em_falha(banco):
    with SessaoGrafo(contexto(banco, Cliente(RuntimeError("falha inesperada"))), "n1") as sessao:
        thread = sessao.thread_id
        with pytest.raises(RuntimeError, match="falha inesperada"):
            sessao.nova_solicitacao("VPN caiu")
    repeticao = mensagem(chamada=("consultar_status_servico", {"servico": "vpn"}))
    cliente = Cliente(*[repeticao] * 4)
    with SessaoGrafo(contexto(banco, cliente), "n1", thread_id=thread) as sessao:
        resultado = sessao.continuar()
        assert resultado["rodadas"] == 5 and len(cliente.requisicoes) == 4
        assert len(resultado["chamadas"]) == 3
        assert "limite de cinco" in resultado["resposta"]


def test_falha_na_ultima_rodada_nao_reabre_orcamento(banco):
    repeticao = mensagem(chamada=("consultar_status_servico", {"servico": "vpn"}))
    cliente = Cliente(*([repeticao] * 4), RuntimeError("última rodada interrompida"))
    with SessaoGrafo(contexto(banco, cliente), "n1") as sessao:
        thread = sessao.thread_id
        with pytest.raises(RuntimeError, match="última rodada"):
            sessao.nova_solicitacao("VPN caiu")
    sem_modelo = Cliente()
    with SessaoGrafo(contexto(banco, sem_modelo), "n1", thread_id=thread) as sessao:
        resultado = sessao.continuar()
        assert resultado["rodadas"] == 5 and resultado["chamadas_usadas"] == 4
        assert sem_modelo.requisicoes == []
        assert "limite de cinco" in resultado["resposta"]


def test_auto_usa_mesmo_modelo_e_exige_fonte_n2(banco):
    cliente = Cliente(mensagem('{"rota":"n2"}'))
    with SessaoGrafo(contexto(banco, cliente), "auto") as sessao:
        resultado = sessao.nova_solicitacao("Investigue a infraestrutura")
    assert resultado["rodadas"] == 1 and "Selecione uma infraestrutura" in resultado["resposta"]
    assert len(cliente.requisicoes) == 1
    cliente = Cliente(mensagem('{"rota":"n1"}'), mensagem("Atendimento N1"))
    with SessaoGrafo(contexto(banco, cliente), "auto") as sessao:
        resultado = sessao.nova_solicitacao("Consulte o chamado")
    assert resultado["resposta"] == "Atendimento N1" and resultado["rodadas"] == 2
    assert {req["model"] for req in cliente.requisicoes} == {grafo.MODELO}


def test_auto_roteia_n2_com_fonte_e_conta_classificacao(base_indexada, provedor_falso):
    relato = "VPN com problema"
    provedor_falso.vetores_consulta["vpn: " + relato] = provedor_falso.vetores["vpn"]
    identidade = ContextoUsuario("gabriel", "consulta")
    n1 = ExecutorFerramentas(base_indexada, identidade, provedor_embeddings=provedor_falso)
    n2 = ExecutorFerramentas(base_indexada, identidade, provedor_embeddings=provedor_falso,
                             simulador=InfraestruturaSimulada.carregar("CEN-001"))
    cliente = Cliente(mensagem('{"rota":"n2"}'), mensagem(chamada=("consultar_status_servico", {"servico": "vpn"})),
                      mensagem('{"hipoteses":[],"proximos_passos":[]}'))
    with SessaoGrafo(ContextoGrafo(n1, n2, cliente), "auto") as sessao:
        resultado = sessao.nova_solicitacao(relato)
    assert resultado["rota"] == "n2" and resultado["rodadas"] == 3
    assert resultado["diagnostico"]["causa_raiz"]["codigo"] == "certificado_expirado"
    assert all("criar_chamado" not in [tool["function"]["name"] for tool in req.get("tools", [])] for req in cliente.requisicoes)


def test_migracao_v3_preserva_chamados_e_auditoria(tmp_path):
    banco = BancoDados(tmp_path / "v3.db")
    with banco.transacao(escrita=True) as conexao:
        BancoDados._criar_schema_inicial(conexao)
        for comando in (*SCHEMA_RAG, *SCHEMA_INVESTIGACAO):
            conexao.execute(comando)
        conexao.execute("INSERT INTO auditoria (momento, solicitacao_id, execucao_id, usuario, perfil, ferramenta, evento, argumentos) VALUES ('data','s','e','u','consulta','x','sucesso','{}')")
        conexao.execute("PRAGMA user_version=3")
    banco.inicializar()
    banco.inicializar()
    assert quantos(banco, "chamados") == 6 and quantos(banco, "auditoria") == 1
    with banco.transacao() as conexao:
        assert conexao.execute("PRAGMA user_version").fetchone()[0] == 4
        assert conexao.execute("SELECT COUNT(*) FROM operacoes_escrita").fetchone()[0] == 0


def test_terminal_pausa_e_reabre_confirmacao(banco, monkeypatch, capsys):
    import main
    def executar_terminal(argumentos, cliente, entradas):
        monkeypatch.setattr("sys.argv", ["main.py", "--banco", str(banco.caminho), *argumentos])
        monkeypatch.setattr(main, "ContextoGrafo", lambda n1, n2, **kwargs: ContextoGrafo(n1, n2, cliente, **kwargs))
        respostas = iter(entradas)
        def entrada(_):
            resposta = next(respostas)
            if isinstance(resposta, BaseException):
                raise resposta
            return resposta
        monkeypatch.setattr("builtins.input", entrada)
        main.main()
    executar_terminal([], Cliente(mensagem(chamada=("criar_chamado", DADOS_ERP))), ["Abra chamado", KeyboardInterrupt()])
    assert quantos(banco, "chamados") == 6
    thread = linha_operacao(banco)["thread_id"]
    assert "Sessão preservada" in capsys.readouterr().out
    executar_terminal(["--thread", thread], Cliente(mensagem("Chamado criado")), ["s", "sair"])
    assert quantos(banco, "chamados") == 7
    assert "Chamado CH-1007 criado." in capsys.readouterr().out
