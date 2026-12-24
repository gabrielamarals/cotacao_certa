import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from laboratorio import erp, observador, operar
from laboratorio.telemetria import RegistroEventos, ler_eventos


class BancoFalso:
    def __init__(self, disponivel=True):
        self.disponivel = disponivel
        self.consultas = 0

    def verificar(self):
        if not self.disponivel:
            raise psycopg.OperationalError("falha simulada; senha=credencial-ficticia")

    def listar_pedidos(self):
        self.consultas += 1
        self.verificar()
        return [{"id": 1, "cliente": "Fictício", "status": "pendente", "total_centavos": 100}]


def amostras(texto):
    return { (amostra.name, tuple(sorted(amostra.labels.items()))): amostra.value
            for familia in text_string_to_metric_families(texto)
            for amostra in familia.samples }


def app_erp(tmp_path, banco):
    controle = tmp_path / "falha.json"
    app = erp.criar_app(banco, erp.ControleLaboratorio(controle), tmp_path / "logs")
    return app, controle, tmp_path / "logs"


def test_erp_consulta_o_banco_e_instrumenta_requisicao(tmp_path):
    banco = BancoFalso()
    app, _, logs = app_erp(tmp_path, banco)
    with TestClient(app) as cliente:
        assert cliente.get("/health/live").status_code == 200
        assert cliente.get("/health/ready").status_code == 200
        resposta = cliente.get("/pedidos")
        assert resposta.status_code == 200
        assert resposta.json()["pedidos"][0]["id"] == 1
        assert resposta.headers["X-ResolveAI-Lab"] == erp.IDENTIDADE_LAB
        assert banco.consultas == 1
        dados = amostras(cliente.get("/metrics").text)
        assert dados[("erp_http_requests_total", (("metodo", "GET"), ("rota", "/pedidos"), ("status", "200")))] == 1
        assert dados[("erp_http_request_duration_seconds_count", (("rota", "/pedidos"),))] == 1
        assert dados[("erp_db_up", ())] == 1
        assert dados[("erp_db_query_duration_seconds_count", (("operacao", "listar_pedidos"),))] == 1

    eventos = ler_eventos(logs, 100)
    pedido = next(e for e in eventos if e.get("rota") == "/pedidos")
    assert pedido["status_http"] == 200
    assert pedido["duracao_ms"] >= 0
    assert pedido["request_id"]


def test_banco_indisponivel_erp_continua_vivo_e_registra_503(tmp_path):
    app, _, logs = app_erp(tmp_path, BancoFalso(disponivel=False))
    with TestClient(app) as cliente:
        assert cliente.get("/health/live").status_code == 200
        assert cliente.get("/health/ready").status_code == 503
        assert cliente.get("/pedidos").status_code == 503
        dados = amostras(cliente.get("/metrics").text)
        assert dados[("erp_db_up", ())] == 0
        assert dados[("erp_db_errors_total", (("operacao", "listar_pedidos"),))] == 1
    eventos = ler_eventos(logs, 100)
    assert any(e["evento"] == "DB_OPERATION_FAILED" for e in eventos)
    assert "credencial-ficticia" not in json.dumps(eventos)


def test_falhas_aplicacao_produzem_latencia_e_500_e_restauram(tmp_path):
    banco = BancoFalso()
    app, controle, logs = app_erp(tmp_path, banco)
    with TestClient(app) as cliente:
        controle.write_text('{"modo":"latencia"}', encoding="utf-8")
        inicio = time.perf_counter()
        resposta = cliente.get("/pedidos")
        assert resposta.status_code == 200
        assert time.perf_counter() - inicio >= 0.7

        controle.write_text('{"modo":"erro_http"}', encoding="utf-8")
        assert cliente.get("/pedidos").status_code == 500
        assert cliente.get("/health/ready").status_code == 200

        controle.write_text('{"modo":"normal"}', encoding="utf-8")
        assert cliente.get("/pedidos").status_code == 200
        dados = amostras(cliente.get("/metrics").text)
        assert dados[("erp_http_requests_total", (("metodo", "GET"), ("rota", "/pedidos"), ("status", "500")))] == 1
        assert dados[("erp_application_processing_seconds_sum", ())] >= 0.7
        assert dados[("erp_db_up", ())] == 1
    eventos = ler_eventos(logs, 100)
    assert any(e["evento"] == "HTTP_INTERNAL_ERROR" for e in eventos)
    assert any(e.get("duracao_ms", 0) >= 700 and e.get("rota") == "/pedidos" for e in eventos)
    assert all("modo" not in e for e in eventos)


@pytest.mark.parametrize("conteudo", ["", "{}", '{"modo":"qualquer"}', '{"modo":"normal","comando":"x"}', "[]"])
def test_controle_malformado_mantem_modo_normal(tmp_path, conteudo):
    arquivo = tmp_path / "falha.json"
    arquivo.write_text(conteudo, encoding="utf-8")
    assert erp.ControleLaboratorio(arquivo).obter() == erp.ModoFalha.NORMAL


def test_logs_ignorando_arquivo_estranho_e_linha_malformada(tmp_path):
    registros = RegistroEventos(tmp_path)
    registros.emitir("HTTP_REQUEST", rota="/pedidos", status_http=200)
    registros.emitir("DB_OPERATION_FAILED", operacao="teste")
    registros.fechar()
    (tmp_path / "outro.log").write_text('{"servico":"erp","evento":"INTRUSO"}', encoding="utf-8")
    with (tmp_path / "erp.jsonl").open("a", encoding="utf-8") as arquivo:
        arquivo.write("linha invalida\n")
    assert len(ler_eventos(tmp_path, 100)) == 2
    assert ler_eventos(tmp_path, 1, "DB_OPERATION_FAILED")[0]["evento"] == "DB_OPERATION_FAILED"
    assert ler_eventos(tmp_path, 100, desde=datetime.now(timezone.utc) + timedelta(seconds=10)) == []
    with pytest.raises(ValueError):
        ler_eventos(tmp_path, 101)


def criar_sondas(banco, status=200, transporte_falha=False):
    def responder(request):
        assert request.url.path == "/pedidos"
        if transporte_falha:
            raise httpx.ConnectError("ERP ausente", request=request)
        return httpx.Response(status, headers={"X-ResolveAI-Lab": erp.IDENTIDADE_LAB})
    cliente = httpx.Client(base_url="http://erp", transport=httpx.MockTransport(responder))
    return observador.SondasInfraestrutura(cliente, banco)


def test_sondas_independentes():
    sondas = criar_sondas(BancoFalso(disponivel=False), status=503)
    try:
        sondas.executar_uma_vez()
        estado = sondas.estado()["servicos"]
        assert estado["erp"]["estado"] == "degradado"
        assert estado["erp"]["status_http"] == 503
        assert estado["banco_erp"]["estado"] == "indisponivel"
        dados = amostras(observador.generate_latest(sondas.registro).decode())
        assert dados[("lab_postgres_up", ())] == 0
        assert dados[("lab_erp_probe_http_status", ())] == 503
    finally:
        sondas.fechar()


def test_sonda_distingue_erp_inalcancavel_de_banco_saudavel():
    sondas = criar_sondas(BancoFalso(), transporte_falha=True)
    try:
        sondas.executar_uma_vez()
        estado = sondas.estado()["servicos"]
        assert estado["erp"]["estado"] == "indisponivel"
        assert estado["banco_erp"]["estado"] == "disponivel"
    finally:
        sondas.fechar()


def test_amostra_expirada_nao_indica_estado_atual(monkeypatch):
    sondas = criar_sondas(BancoFalso())
    try:
        assert sondas.estado()["servicos"]["erp"]["estado"] == "sem_dados"
        sondas.executar_uma_vez()
        antes = time.time()
        monkeypatch.setattr(observador.time, "time", lambda: antes + 21)
        estado = sondas.estado()["servicos"]
        assert not estado["erp"]["atual"]
        assert estado["erp"]["estado"] == "sem_dados"
    finally:
        sondas.fechar()


def prometheus_falso(consultas=None, falhar=False):
    def responder(request):
        if falhar:
            return httpx.Response(503)
        consulta = request.url.params["query"]
        if consultas is not None:
            consultas.append(consulta)
        valores = [] if consulta == "erp_db_up" else [
            {"metric": {}, "value": [1700000000, "NaN" if consulta == "lab_postgres_up" else "0"]}
        ]
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": valores}})
    return observador.ConsultasPrometheus(
        httpx.Client(base_url="http://prometheus", transport=httpx.MockTransport(responder))
    )


def test_observador_expoe_estado_logs_e_catalogo_prometheus(tmp_path):
    registros = RegistroEventos(tmp_path)
    registros.emitir("HTTP_REQUEST", rota="/pedidos", status_http=200)
    registros.fechar()
    sondas = criar_sondas(BancoFalso())
    sondas.executar_uma_vez()
    consultas = []
    app = observador.criar_app(sondas, prometheus_falso(consultas), tmp_path, executar_sondas=False)
    with TestClient(app) as cliente:
        assert cliente.get("/health/live").json()["laboratorio"] == "resolveai-v05"
        assert cliente.get("/estado").json()["servicos"]["banco_erp"]["estado"] == "disponivel"
        assert len(cliente.get("/logs?limite=1").json()["logs"]) == 1
        assert cliente.get("/logs?limite=101").status_code == 422
        assert cliente.get("/logs?desde=2026-01-01T00:00:00").status_code == 422

        dados = cliente.get("/metricas?janela=30&query=arbitraria").json()["metricas"]
        valores = {m["nome"]: m["valor"] for m in dados}
        assert valores["erp_db_up"] is None
        assert valores["sonda_postgres_up"] is None
        assert valores["pedidos_500_total"] == 0
        assert "arbitraria" not in consultas
        assert len(consultas) == len(observador.ConsultasPrometheus._catalogo(30))
        assert cliente.get("/metricas?janela=1000").status_code == 422
        assert cliente.post("/logs").status_code == 405
        assert cliente.delete("/estado").status_code == 405
        assert cliente.post("/metricas").status_code == 405


def test_prometheus_indisponivel_observador_ainda_consulta_logs(tmp_path):
    sondas = criar_sondas(BancoFalso())
    app = observador.criar_app(sondas, prometheus_falso(falhar=True), tmp_path, executar_sondas=False)
    with TestClient(app) as cliente:
        assert cliente.get("/metricas").status_code == 503
        assert cliente.get("/logs").status_code == 200
        assert cliente.get("/health/live").status_code == 200


def test_compose_limita_portas_volumes_e_memoria():
    caminho = Path(__file__).resolve().parents[1] / "compose.yaml"
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    servicos = dados["services"]
    assert dados["name"] == "resolveai-v05"
    assert set(servicos) == {"erp", "postgres", "prometheus", "observador"}
    assert servicos["erp"]["ports"] == ["127.0.0.1:18080:8000"]
    assert servicos["observador"]["ports"] == ["127.0.0.1:18081:8001"]
    assert "ports" not in servicos["postgres"]
    assert "ports" not in servicos["prometheus"]
    assert "logs_erp:/var/log/resolveai:ro" in servicos["observador"]["volumes"]
    assert "./controle:/controle:ro" in servicos["erp"]["volumes"]
    assert not any("controle" in volume for volume in servicos["observador"]["volumes"])
    assert sum(int(s["mem_limit"].removesuffix("m")) for s in servicos.values()) == 1344
    assert dados["networks"]["privada"]["internal"]
    for servico in servicos.values():
        assert not servico.get("privileged")
        assert servico.get("network_mode") != "host"
        assert all("docker.sock" not in str(volume) for volume in servico.get("volumes", []))


def test_driver_recusa_projeto_compose_de_outra_pasta(monkeypatch):
    docker = operar.DockerLaboratorio.__new__(operar.DockerLaboratorio)
    docker._base = ("--context", "desktop-linux")
    respostas = iter(["abc", str(Path("outro-projeto/compose.yaml").resolve())])
    monkeypatch.setattr(docker, "_docker", lambda *args: next(respostas))
    with pytest.raises(operar.ErroLaboratorio, match="outra localização"):
        docker.validar_projeto()


def test_erro_interno_inesperado_tambem_eh_medido(tmp_path):
    class BancoComErro(BancoFalso):
        def listar_pedidos(self):
            raise RuntimeError("detalhe interno confidencial")

    app, _, logs = app_erp(tmp_path, BancoComErro())
    with TestClient(app) as cliente:
        resposta = cliente.get("/pedidos")
        assert resposta.status_code == 500
        assert "detalhe interno" not in resposta.text
        dados = amostras(cliente.get("/metrics").text)
        assert dados[("erp_http_requests_total", (("metodo", "GET"), ("rota", "/pedidos"), ("status", "500")))] == 1
    eventos = ler_eventos(logs, 100)
    assert any(evento["evento"] == "HTTP_UNEXPECTED_ERROR" for evento in eventos)
    assert "detalhe interno confidencial" not in json.dumps(eventos)
