from datetime import datetime, timedelta, timezone

import httpx
import pytest
from ollama import ChatResponse

from autorizacao import ContextoUsuario
from diagnostico import PropostaDiagnostico, formatar_diagnostico, validar_diagnostico
from infraestrutura_real import InfraestruturaReal, URL_OBSERVADOR
from investigacao import investigar, MAX_CHAMADAS_N2, MAX_RODADAS_N2
from tools import ExecutorFerramentas


def infraestrutura(http=200, banco=1, duracao=15, *, antigo=False, evento=None):
    momento = datetime.now(timezone.utc) - timedelta(seconds=45 if antigo else 1)
    horario = momento.isoformat()
    requisicoes = []
    logs = [{"evento": "HTTP_REQUEST", "timestamp": horario, "servico": "erp", "rota": "/pedidos",
             "duracao_ms": duracao, "status_http": http, "request_id": "req-1"}]
    if evento:
        logs.append({"evento": evento, "timestamp": horario, "servico": "erp", "rota": "/pedidos",
                     "duracao_ms": duracao, "operacao": "listar_pedidos", "request_id": "req-1"})
    metricas = {
        "observador_scrape_up": 1, "erp_scrape_up": 1, "sonda_erp_observado_em_unix": momento.timestamp(),
        "sonda_postgres_observado_em_unix": momento.timestamp(), "sonda_erp_status_http": http,
        "sonda_erp_duracao_seg": duracao / 1000, "sonda_postgres_up": banco,
        "erp_latencia_p95_seg": duracao / 1000, "taxa_erros_5xx_pct": 100 if http >= 500 else 0,
    }

    def responder(request):
        requisicoes.append(request)
        assert request.method == "GET"
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 18081
        resposta = {"laboratorio": "resolveai-v05"}
        if request.url.path == "/estado":
            resposta["servicos"] = {
                "erp": {"estado": "disponivel" if http == 200 else "degradado", "atual": True,
                        "observado_em": horario, "status_http": http, "duracao_ms": duracao},
                "banco_erp": {"estado": "disponivel" if banco else "indisponivel", "atual": True,
                               "observado_em": horario},
            }
        elif request.url.path == "/logs":
            assert request.url.params["limite"] == "100" and "desde" in request.url.params
            resposta["logs"] = logs
        elif request.url.path == "/metricas":
            assert request.url.params["janela"] == "30"
            resposta["metricas"] = [{"nome": nome, "valor": valor, "avaliado_em": horario} for nome, valor in metricas.items()]
        else:
            pytest.fail(f"Rota inesperada {request.url}")
        return httpx.Response(200, json=resposta)

    cliente = httpx.Client(base_url=URL_OBSERVADOR, transport=httpx.MockTransport(responder))
    return InfraestruturaReal(cliente), requisicoes


class ClienteFalso:
    def __init__(self):
        self.requisicoes = []

    def chat(self, **kwargs):
        self.requisicoes.append(kwargs)
        if len(self.requisicoes) == 1:
            return ChatResponse(message={"role": "assistant", "tool_calls": [{"function": {
                "name": "consultar_status_servico", "arguments": {"servico": "erp"},
            }}]})
        return ChatResponse(message={"role": "assistant", "content": '{"hipoteses":[],"proximos_passos":[]}'})


@pytest.mark.parametrize("http,banco_up,duracao,evento,causa,afetados", [
    (200, 1, 15, None, None, []),
    (503, 0, 4000, "DB_OPERATION_FAILED", "banco_erp_indisponivel", ["banco_erp", "erp"]),
    (200, 1, 810, "APPLICATION_PROCESSING_SLOW", "processamento_lento_erp", ["erp"]),
    (500, 1, 15, "HTTP_INTERNAL_ERROR", "erro_http_erp", ["erp"]),
])
def test_investigacao_real_usa_contrato_e_auditoria(base_indexada, provedor_falso, http, banco_up, duracao, evento, causa, afetados):
    fonte, requisicoes = infraestrutura(http, banco_up, duracao, evento=evento)
    relato = "ERP apresenta erro ou lentidão"
    provedor_falso.vetores_consulta["ERP: " + relato] = provedor_falso.vetores["erp"]
    operacional = ExecutorFerramentas(base_indexada, ContextoUsuario("testador", "operador_n1"), lambda _: True)
    assert operacional.executar("criar_chamado", {"servico": "erp", "prioridade": "media", "tipo": "desempenho",
                                                   "escopo": "geral", "resumo": "Lentidão relatada"})["ok"]
    executor = ExecutorFerramentas(base_indexada, ContextoUsuario("testador", "operador_n1"),
                                   provedor_embeddings=provedor_falso, infraestrutura_real=fonte)
    try:
        resultado = investigar(relato, executor, ClienteFalso())
    finally:
        fonte.cliente.close()
    diagnostico = resultado.diagnostico
    assert diagnostico["ambiente"] == "real"
    assert diagnostico["servicos_afetados"] == afetados
    assert (diagnostico["causa_raiz"] or {}).get("codigo") == causa
    assert diagnostico["fontes_rag"] and requisicoes
    assert any(e["fonte"] == "sqlite-chamados" for e in diagnostico["evidencias"])
    assert resultado.rodadas <= MAX_RODADAS_N2 and len(resultado.chamadas) <= MAX_CHAMADAS_N2
    if causa:
        evidencias = {e["id"]: e for e in diagnostico["evidencias"]}
        fundamentos = [evidencias[id_e] for id_e in diagnostico["causa_raiz"]["evidencias"]]
        assert {"status", "log", "metrica"} <= {e["tipo"] for e in fundamentos}
        assert {"erp-jsonl", "prometheus-sonda", "sonda-observador"} <= {e["fonte"] for e in fundamentos}
    with base_indexada.transacao() as conexao:
        auditoria = conexao.execute("SELECT cenario, referencias FROM auditoria WHERE evento='sucesso' AND solicitacao_id=?",
                                     (resultado.id,)).fetchall()
        assert auditoria and all(linha[0] == "LAB-REAL" for linha in auditoria)
        assert any("MET-LIVE" in linha[1] for linha in auditoria)


def test_telemetria_expirada_nao_e_convertida_em_fato_atual():
    fonte, _ = infraestrutura(503, 0, 1800, antigo=True, evento="DB_OPERATION_FAILED")
    with fonte.cliente:
        status = fonte.consultar_status_servico("postgresql")
        metricas = fonte.consultar_metricas("banco_erp")
        assert status["status"] == "sem_dados"
        assert metricas["evidencias"] == []
        assert fonte.consultar_dependencias("ERP")["dependencias"] == ["banco_erp"]


@pytest.mark.parametrize("resposta", [httpx.Response(503), httpx.Response(200, json={"laboratorio": "outro"})])
def test_indisponibilidade_monitoramento_e_auditada_sem_fallback(banco, resposta):
    with httpx.Client(base_url=URL_OBSERVADOR, transport=httpx.MockTransport(lambda _: resposta)) as cliente:
        executor = ExecutorFerramentas(banco, infraestrutura_real=InfraestruturaReal(cliente))
        resultado = executor.executar("consultar_status_servico", {"servico": "erp"})
        assert resultado["codigo"] == "monitoramento_indisponivel"
        assert "evidencias" not in resultado
        assert executor.executar("consultar_status_servico", {"servico": "vpn"})["codigo"] == "servico_sem_monitoramento"
        assert executor.executar("criar_chamado", {})["codigo"] == "sem_permissao"
        assert executor.executar("consultar_logs", {"servico": "erp", "url": "https://outro"})["codigo"] == "argumentos_invalidos"
        assert executor.executar("executar_docker", {})["codigo"] == "ferramenta_desconhecida"
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 6
        recusas = conexao.execute("SELECT codigo_resultado FROM auditoria WHERE evento='recusada'").fetchall()
        assert ("monitoramento_indisponivel",) in [tuple(linha) for linha in recusas]


def test_erro_503_nao_confirma_erro_500_anterior():
    fonte, _ = infraestrutura(503, 0, 4000, evento="HTTP_INTERNAL_ERROR")
    with fonte.cliente:
        observacoes = {
            e["id"]: e for resultado in (fonte.consultar_dependencias("erp"), fonte.consultar_logs("erp"), fonte.consultar_metricas("erp"))
            for e in resultado["evidencias"]
        }
    diagnostico = validar_diagnostico("ERP com erro", fonte.instante, observacoes, {}, None, real=True).diagnostico
    assert diagnostico["causa_raiz"] is None
    assert diagnostico["hipoteses"][0]["classificacao"] == "refutada"


def test_sonda_atual_contradiz_metrica_de_erro_anterior():
    fonte, _ = infraestrutura(500, 1, 15, evento="HTTP_INTERNAL_ERROR")
    with fonte.cliente:
        observacoes = {e["id"]: e for resultado in (fonte.consultar_dependencias("erp"), fonte.consultar_logs("erp"), fonte.consultar_metricas("erp"))
                       for e in resultado["evidencias"]}
    observacoes["STS-LIVE-ERP"]["status_http"] = 200
    observacoes["STS-LIVE-ERP"]["duracao_ms"] = 820
    diagnostico = validar_diagnostico("ERP com erro", fonte.instante, observacoes, {}, None, real=True).diagnostico
    assert diagnostico["causa_raiz"] is None
    assert diagnostico["hipoteses"][0]["classificacao"] == "refutada"


def test_hipotese_real_precisa_apontar_componente_compativel():
    fonte, _ = infraestrutura()
    with fonte.cliente:
        observacoes = {e["id"]: e for e in fonte.consultar_dependencias("erp")["evidencias"]}
    proposta = PropostaDiagnostico.model_validate({"hipoteses": [
        {"codigo": "banco_erp_indisponivel", "servico": "erp", "evidencias": ["STS-LIVE-ERP"]},
    ], "proximos_passos": []})
    diagnostico = validar_diagnostico("ERP com erro", fonte.instante, observacoes, {}, proposta, real=True).diagnostico
    assert not diagnostico["hipoteses"]
    assert "HTTP 200" in formatar_diagnostico(diagnostico)
    assert "fonte: sonda-observador" in formatar_diagnostico(diagnostico)
