import json
from copy import deepcopy

import pytest
from ollama import ChatResponse

from autorizacao import ContextoUsuario
from avaliar import PASTA_AVALIACAO, avaliar_resultado, consolidar
from database import BancoDados, SCHEMA_RAG
from diagnostico import PropostaDiagnostico, validar_diagnostico
from investigacao import MAX_CHAMADAS_N2, MAX_RODADAS_N2, ResultadoInvestigacao, investigar
from simulador import InfraestruturaSimulada, catalogo_cenarios
from tools import ExecutorFerramentas


def coletar(simulador, consultas):
    observacoes = {}
    for ferramenta, servico in consultas:
        resultado = getattr(simulador, ferramenta)(servico)
        observacoes.update({e["id"]: e for e in resultado["evidencias"]})
    return observacoes


def validar(simulador, observacoes, proposta=None):
    return validar_diagnostico(simulador.relato, simulador.instante, observacoes, {}, proposta)


def todas_observacoes(simulador):
    consultas = [
        (ferramenta, servico)
        for servico in simulador.servicos
        for ferramenta in ("consultar_status_servico", "consultar_dependencias",
                           "consultar_logs", "consultar_metricas", "consultar_alteracoes_recentes")
    ]
    return coletar(simulador, consultas)


ESPERADOS = json.loads((PASTA_AVALIACAO / "resultados_esperados.json").read_text(encoding="utf-8-sig"))


@pytest.mark.parametrize("esperado", ESPERADOS, ids=[caso["id"] for caso in ESPERADOS])
def test_regras_completas_no_simulador(esperado):
    simulador = InfraestruturaSimulada.carregar(esperado["id"])
    observacoes = todas_observacoes(simulador)
    diagnostico = validar(simulador, observacoes).diagnostico
    causa = diagnostico["causa_raiz"]

    assert diagnostico["estado"] == esperado["estado"]
    assert diagnostico["servicos_afetados"] == esperado["servicos_afetados"]
    if esperado["causa"]:
        assert {chave: causa[chave] for chave in ("codigo", "servico")} == esperado["causa"]
        assert {"log", "metrica", "status"} <= {observacoes[id_e]["tipo"] for id_e in causa["evidencias"]}
    else:
        assert causa is None


@pytest.mark.parametrize("ferramenta", ["consultar_logs", "consultar_metricas", "consultar_alteracoes_recentes"])
def test_evidencia_isolada_nao_confirma_causa(ferramenta):
    simulador = InfraestruturaSimulada.carregar("CEN-001")
    observacoes = coletar(simulador, [("consultar_status_servico", "vpn"), (ferramenta, "vpn")])

    assert validar(simulador, observacoes).diagnostico["causa_raiz"] is None


def test_confirmacao_exige_fontes_independentes_e_coerencia_temporal():
    simulador = InfraestruturaSimulada.carregar("CEN-001")
    observacoes = coletar(simulador, [
        ("consultar_status_servico", "vpn"), ("consultar_logs", "vpn"), ("consultar_metricas", "vpn")
    ])
    assert validar(simulador, observacoes).diagnostico["causa_raiz"]

    mesma_fonte = deepcopy(observacoes)
    mesma_fonte["MET-002"]["fonte"] = mesma_fonte["LOG-001"]["fonte"]
    assert validar(simulador, mesma_fonte).diagnostico["causa_raiz"] is None

    antiga = deepcopy(observacoes)
    antiga["MET-002"]["horario"] = "2026-06-15T09:32:00Z"
    assert validar(simulador, antiga).diagnostico["causa_raiz"] is None


def test_metrica_recente_contradiz_hipotese():
    simulador = InfraestruturaSimulada.carregar("CEN-001")
    observacoes = coletar(simulador, [
        ("consultar_status_servico", "vpn"), ("consultar_logs", "vpn"), ("consultar_metricas", "vpn")
    ])
    observacoes["MET-NOVA"] = {**observacoes["MET-001"], "id": "MET-NOVA", "valor": 0, "horario": "2026-06-15T09:59:00Z"}

    resultado = validar(simulador, observacoes).diagnostico
    assert resultado["causa_raiz"] is None
    assert resultado["hipoteses"][0]["classificacao"] == "refutada"


def test_dependencia_precisa_ser_observada_para_atribuir_falha_propaga():
    simulador = InfraestruturaSimulada.carregar("CEN-014")
    observacoes = coletar(simulador, [
        ("consultar_status_servico", "erp"), ("consultar_status_servico", "banco_erp"),
        ("consultar_logs", "banco_erp"), ("consultar_metricas", "banco_erp"),
    ])
    assert validar(simulador, observacoes).diagnostico["causa_raiz"] is None
    observacoes.update(coletar(simulador, [("consultar_dependencias", "erp")]))
    causa = validar(simulador, observacoes).diagnostico["causa_raiz"]
    assert causa["servico"] == "banco_erp"
    assert "DEP-ERP-BANCO-ERP" in causa["evidencias"]
    assert "DEP-ERP-AUTENTICACAO" not in causa["evidencias"]


def test_referencia_inventada_e_historico_nao_confirmam_causa():
    simulador = InfraestruturaSimulada.carregar("CEN-019")
    observacoes = {e["id"]: e for e in simulador.buscar_incidentes_semelhantes("e-mail login")["evidencias"]}
    proposta = PropostaDiagnostico.model_validate({
        "hipoteses": [{"codigo": "certificado_expirado", "servico": "email", "evidencias": ["LOG-999"]}],
        "proximos_passos": [],
    })

    resultado = validar(simulador, observacoes, proposta)
    assert resultado.diagnostico["causa_raiz"] is None
    assert resultado.referencias_invalidas == ["LOG-999"]


def test_duas_causas_corroboradas_nao_viram_causa_unica():
    simulador = InfraestruturaSimulada.carregar("CEN-001")
    observacoes = todas_observacoes(simulador)
    observacoes["LOG-099"] = {
        **observacoes["LOG-001"], "id": "LOG-099", "codigo": "LIMITE_SESSOES",
    }
    observacoes["MET-099"] = {
        **observacoes["MET-002"], "id": "MET-099", "nome": "utilizacao_sessoes", "valor": 100,
    }
    resultado = validar(simulador, observacoes).diagnostico
    assert resultado["causa_raiz"] is None
    assert {h["classificacao"] for h in resultado["hipoteses"]} == {"provavel"}


def test_simulador_isola_status_e_auditoria_do_modo_operacional(banco):
    simulador = InfraestruturaSimulada.carregar("CEN-009")
    executor = ExecutorFerramentas(banco, ContextoUsuario("teste", "operador_n1"), simulador=simulador)

    consulta = executor.executar("consultar_status_servico", {"servico": "internet"})
    assert consulta["status"] == "instavel"
    assert executor.executar("criar_chamado", {})["codigo"] == "sem_permissao"
    assert executor.executar("adicionar_observacao", {})["codigo"] == "sem_permissao"
    nomes = {f["function"]["name"] for f in executor.esquemas_disponiveis()}
    assert "consultar_logs" in nomes and "criar_chamado" not in nomes
    assert executor.executar("consultar_logs", {"servico": "rede"})["codigo"] == "servico_ambiguo"
    assert executor.executar("executar_powershell", {"cmd": "qualquer"})["codigo"] == "ferramenta_desconhecida"

    with banco.transacao() as conexao:
        assert conexao.execute("SELECT status FROM servicos WHERE nome='internet'").fetchone()[0] == "indisponivel"
        assert conexao.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 6
        linha = conexao.execute("SELECT cenario, referencias, duracao_ms FROM auditoria WHERE evento='sucesso'").fetchone()
        assert linha["cenario"] == "CEN-009"
        assert json.loads(linha["referencias"]) == ["STS-INTERNET"]
        assert linha["duracao_ms"] >= 0


def test_simulador_rejeita_cenario_invalido_e_nao_muta_registros():
    with pytest.raises(ValueError):
        InfraestruturaSimulada.carregar("../resultados_esperados.json")
    assert len(catalogo_cenarios()) == 20
    simulador = InfraestruturaSimulada.carregar("CEN-001")
    resultado = simulador.consultar_logs("vpn")
    resultado["evidencias"][0]["codigo"] = "FALSO"
    assert simulador.consultar_logs("vpn")["evidencias"][0]["codigo"] == "CERTIFICADO_EXPIRADO"


def resposta_modelo(chamadas=(), texto=""):
    return ChatResponse(message={
        "role": "assistant", "content": texto,
        "tool_calls": [{"function": {"name": nome, "arguments": argumentos}} for nome, argumentos in chamadas],
    })


class ClienteFalsoN2:
    def __init__(self, respostas):
        self.respostas = iter(respostas)
        self.requisicoes = []

    def chat(self, **requisicao):
        requisicao["messages"] = list(requisicao["messages"])
        self.requisicoes.append(requisicao)
        return next(self.respostas)


def executor_n2(banco, provedor_falso, cenario):
    return ExecutorFerramentas(
        banco, ContextoUsuario("teste-n2", "consulta"), provedor_embeddings=provedor_falso,
        simulador=InfraestruturaSimulada.carregar(cenario),
    )


def test_agente_adapta_investigacao_a_dependencia(base_indexada, provedor_falso):
    executor = executor_n2(base_indexada, provedor_falso, "CEN-014")
    provedor_falso.vetores_consulta["erp: ERP apresenta erro de conexão"] = provedor_falso.vetores["erp"]
    cliente = ClienteFalsoN2([
        resposta_modelo([("consultar_status_servico", {"servico": "erp"}),
                         ("consultar_logs", {"servico": "erp"}),
                         ("consultar_dependencias", {"servico": "erp"})]),
        resposta_modelo(texto=json.dumps({
            "hipoteses": [{"codigo": "pool_esgotado", "servico": "banco_erp", "evidencias": ["LOG-001", "MET-001"]}],
            "proximos_passos": ["encaminhar_n2"],
        })),
    ])

    resultado = investigar("ERP apresenta erro de conexão", executor, cliente)

    assert resultado.diagnostico["causa_raiz"]["servico"] == "banco_erp"
    assert resultado.diagnostico["servicos_afetados"] == ["banco_erp", "erp"]
    assert resultado.diagnostico["fontes_rag"]
    assert resultado.rodadas == 2
    assert len(resultado.chamadas) == 7
    assert any(c["origem"] == "cobertura_evidencias" and c["ferramenta"] == "consultar_logs"
               and c["argumentos"]["servico"] == "banco_erp" for c in resultado.chamadas)
    assert cliente.requisicoes[-1]["format"]["type"] == "object"
    assert "tools" not in cliente.requisicoes[-1]


def test_limite_global_e_rodada_reservada(banco, provedor_falso):
    executor = executor_n2(banco, provedor_falso, "CEN-019")
    cliente = ClienteFalsoN2([
        resposta_modelo([("consultar_status_servico", {"servico": "email"})] * 20),
        resposta_modelo(texto='{"hipoteses":[],"proximos_passos":[]}'),
    ])
    resultado = investigar("E-mail não abre", executor, cliente)

    assert len(resultado.chamadas) == MAX_CHAMADAS_N2
    assert resultado.rodadas <= MAX_RODADAS_N2
    assert resultado.diagnostico["causa_raiz"] is None
    assert "limite_chamadas" in resultado.falhas


def test_limite_de_rodadas(banco, provedor_falso):
    executor = executor_n2(banco, provedor_falso, "CEN-019")
    cliente = ClienteFalsoN2([
        *[resposta_modelo([("ferramenta_invalida", {"servico": "email"})])] * (MAX_RODADAS_N2 - 1),
        resposta_modelo(texto='{"hipoteses":[],"proximos_passos":[]}'),
    ])
    resultado = investigar("E-mail não abre", executor, cliente)
    assert resultado.rodadas == MAX_RODADAS_N2
    assert resultado.diagnostico["causa_raiz"] is None


def test_sintese_invalida_nao_confirma_causa_sem_dados(banco, provedor_falso):
    executor = executor_n2(banco, provedor_falso, "CEN-019")
    cliente = ClienteFalsoN2([
        resposta_modelo(texto="FINALIZAR"),
        resposta_modelo(texto="FINALIZAR"),
        resposta_modelo(texto='{"causa_raiz": "certificado expirado"}'),
    ])
    resultado = investigar("Problema no e-mail", executor, cliente)
    assert resultado.diagnostico["causa_raiz"] is None
    assert "diagnostico_estruturado_invalido" in resultado.falhas


def test_avaliacao_contabiliza_falsa_confirmacao():
    esperado = next(caso for caso in ESPERADOS if caso["id"] == "CEN-019")
    resultado = ResultadoInvestigacao(
        "id", "CEN-019", {"estado": "confirmada", "causa_raiz": {
            "codigo": "certificado_expirado", "servico": "email", "evidencias": ["LOG-999"],
        }, "servicos_afetados": [], "evidencias": []}, 1, [], 100, [],
    )
    caso = avaliar_resultado(resultado, esperado)
    assert not caso["acerto"]
    assert caso["falsa_confirmacao"]
    assert consolidar([caso])["taxa_acerto_pct"] == 0


def test_migracao_v2_acrescenta_auditoria_sem_apagar_registro(tmp_path):
    banco = BancoDados(tmp_path / "v2.db")
    with banco.transacao(escrita=True) as conexao:
        BancoDados._criar_schema_inicial(conexao)
        for comando in SCHEMA_RAG:
            conexao.execute(comando)
        conexao.execute("PRAGMA user_version = 2")
        conexao.execute(
            """
            INSERT INTO auditoria (momento, solicitacao_id, execucao_id, usuario, perfil, ferramenta,
                evento, argumentos, referencias)
            VALUES ('data', 's', 'e', 'usuario', 'consulta', 'buscar_documentacao', 'sucesso', '{}', '[]')
            """
        )
    banco.inicializar()
    with banco.transacao() as conexao:
        assert conexao.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conexao.execute("SELECT referencias, cenario, duracao_ms FROM auditoria").fetchone()[:] == ("[]", None, None)


def test_plano_estruturado_usa_executor_e_completa_evidencias(base_indexada, provedor_falso):
    relato = "VPN com problema"
    provedor_falso.vetores_consulta["vpn: " + relato] = provedor_falso.vetores["vpn"]
    executor = executor_n2(base_indexada, provedor_falso, "CEN-001")
    cliente = ClienteFalsoN2([
        resposta_modelo(texto=json.dumps({"chamadas": [
            {"nome": "consultar_status_servico", "argumentos": {"servico": "vpn"}}
        ]})),
        resposta_modelo(texto='{"hipoteses":[],"proximos_passos":[]}'),
    ])

    resultado = investigar(relato, executor, cliente)

    assert resultado.diagnostico["causa_raiz"]["codigo"] == "certificado_expirado"
    assert resultado.rodadas == 2
    assert resultado.chamadas[0]["origem"] == "modelo_estruturado"
    assert {c["ferramenta"] for c in resultado.chamadas} == {
        "consultar_status_servico", "consultar_logs", "consultar_metricas", "buscar_documentacao",
    }
    assert all(c["origem"] == "cobertura_evidencias" for c in resultado.chamadas[1:])


def test_plano_estruturado_rejeita_operacoes_de_escrita(banco, provedor_falso):
    executor = executor_n2(banco, provedor_falso, "CEN-019")
    cliente = ClienteFalsoN2([
        resposta_modelo(texto=json.dumps({"chamadas": [
            {"nome": "criar_chamado", "argumentos": {"servico": "email"}}
        ]})),
        resposta_modelo(texto='{"chamadas":[]}'),
        resposta_modelo(texto='{"hipoteses":[],"proximos_passos":[]}'),
    ])
    resultado = investigar("E-mail não abre", executor, cliente)

    assert resultado.chamadas == []
    assert "plano_estruturado_invalido" in resultado.falhas
    assert resultado.diagnostico["causa_raiz"] is None
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 6
