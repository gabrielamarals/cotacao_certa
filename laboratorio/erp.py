"""API FastAPI de pedidos fictícios com telemetria real."""

import json
import os
import time
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client import CONTENT_TYPE_LATEST

from laboratorio.banco import BancoERP, BancoLeitura
from laboratorio.telemetria import RegistroEventos, diretorio_logs_padrao

IDENTIDADE_LAB = "resolveai-v05"
ATRASO_SEGUNDOS = 0.8
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 5)
ROTAS = {"/pedidos", "/health/live", "/health/ready"}


class ModoFalha(StrEnum):
    NORMAL = "normal"
    LATENCIA = "latencia"
    ERRO_HTTP = "erro_http"


class ControleLaboratorio:
    """Apenas o operador modifica o arquivo de controle montado no ERP."""

    def __init__(self, caminho: Path):
        self.caminho = caminho

    def obter(self) -> ModoFalha:
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
            if not isinstance(dados, dict) or set(dados) != {"modo"}:
                return ModoFalha.NORMAL
            return ModoFalha(dados["modo"])
        except (OSError, ValueError, TypeError):
            return ModoFalha.NORMAL


class MetricasERP:
    def __init__(self):
        self.registro = CollectorRegistry()
        self.requisicoes = Counter(
            "erp_http_requests_total", "Requisições HTTP reais do ERP.",
            ("rota", "metodo", "status"), registry=self.registro,
        )
        self.duracao = Histogram(
            "erp_http_request_duration_seconds", "Duração da requisição HTTP.",
            ("rota",), buckets=BUCKETS, registry=self.registro,
        )
        self.duracao_banco = Histogram(
            "erp_db_query_duration_seconds", "Tempo da consulta ao PostgreSQL.",
            ("operacao",), buckets=BUCKETS, registry=self.registro,
        )
        self.processamento = Histogram(
            "erp_application_processing_seconds", "Tempo de processamento após a consulta.",
            buckets=BUCKETS, registry=self.registro,
        )
        self.erros_banco = Counter(
            "erp_db_errors_total", "Falhas reais de operações com o PostgreSQL.",
            ("operacao",), registry=self.registro,
        )
        self.banco_disponivel = Gauge(
            "erp_db_up", "Resultado da última operação realizada com o banco.",
            registry=self.registro,
        )
        self.banco_observado_em = Gauge(
            "erp_db_last_observation_timestamp_seconds", "Horário UTC da última operação no banco.",
            registry=self.registro,
        )


def criar_app(
    banco: BancoLeitura | None = None, controle: ControleLaboratorio | None = None,
    diretorio_logs: Path | None = None,
) -> FastAPI:
    repositorio = banco if banco is not None else BancoERP()
    controle = controle if controle is not None else ControleLaboratorio(
        Path(os.environ.get("ERP_CONTROL_FILE", "/controle/falha.json"))
    )
    metricas = MetricasERP()
    pasta_logs = diretorio_logs if diretorio_logs is not None else diretorio_logs_padrao()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        registros = RegistroEventos(pasta_logs)
        app.state.registros = registros
        registros.emitir("APPLICATION_STARTED")
        try:
            yield
        finally:
            registros.fechar()

    app = FastAPI(title="ERP fictício Horizonte", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def registrar_requisicao(request: Request, call_next):
        request.state.request_id = uuid4().hex
        inicio = time.perf_counter()
        try:
            resposta = await call_next(request)
        except Exception as erro:
            app.state.registros.emitir(
                "HTTP_UNEXPECTED_ERROR", request_id=request.state.request_id,
                tipo_erro=type(erro).__name__,
            )
            resposta = JSONResponse(status_code=500, content={"erro": "Falha interna da aplicação."})

        rota = request.url.path if request.url.path in ROTAS else "outro"
        if request.url.path != "/metrics":
            duracao = time.perf_counter() - inicio
            metodo = request.method if request.method in {"GET", "HEAD"} else "OUTRO"
            metricas.requisicoes.labels(rota, metodo, str(resposta.status_code)).inc()
            metricas.duracao.labels(rota).observe(duracao)
            app.state.registros.emitir(
                "HTTP_REQUEST", request_id=request.state.request_id, rota=rota,
                metodo=metodo, status_http=resposta.status_code,
                duracao_ms=round(duracao * 1000, 2),
            )
        resposta.headers["X-ResolveAI-Lab"] = IDENTIDADE_LAB
        return resposta

    def executar_banco(operacao: str, funcao, request: Request):
        inicio = time.perf_counter()
        try:
            resultado = funcao()
            metricas.banco_disponivel.set(1)
            return resultado
        except psycopg.Error as erro:
            metricas.banco_disponivel.set(0)
            metricas.erros_banco.labels(operacao).inc()
            app.state.registros.emitir(
                "DB_OPERATION_FAILED", operacao=operacao,
                request_id=request.state.request_id,
                tipo_erro=type(erro).__name__,
            )
            raise
        finally:
            metricas.banco_observado_em.set(time.time())
            metricas.duracao_banco.labels(operacao).observe(time.perf_counter() - inicio)

    @app.get("/health/live")
    def liveness():
        return {"status": "ok", "servico": "erp", "laboratorio": IDENTIDADE_LAB}

    @app.get("/health/ready")
    def readiness(request: Request):
        try:
            executar_banco("healthcheck", repositorio.verificar, request)
        except psycopg.Error:
            return JSONResponse(status_code=503, content={
                "status": "not_ready", "banco": "indisponivel", "laboratorio": IDENTIDADE_LAB,
            })
        return {"status": "ready", "banco": "disponivel", "laboratorio": IDENTIDADE_LAB}

    @app.get("/pedidos")
    def pedidos(request: Request):
        try:
            dados = executar_banco("listar_pedidos", repositorio.listar_pedidos, request)
        except psycopg.Error:
            return JSONResponse(status_code=503, content={"erro": "Banco de dados indisponível."})

        inicio_processamento = time.perf_counter()
        try:
            modo = controle.obter()
            if modo == ModoFalha.LATENCIA:
                time.sleep(ATRASO_SEGUNDOS)
            if modo == ModoFalha.ERRO_HTTP:
                app.state.registros.emitir(
                    "HTTP_INTERNAL_ERROR", request_id=request.state.request_id,
                    rota="/pedidos", status_http=500,
                )
                return JSONResponse(status_code=500, content={"erro": "Falha interna ao processar pedidos."})
            return {"pedidos": dados}
        finally:
            duracao = time.perf_counter() - inicio_processamento
            metricas.processamento.observe(duracao)
            if duracao >= 0.7:
                app.state.registros.emitir(
                    "APPLICATION_PROCESSING_SLOW", request_id=request.state.request_id,
                    duracao_ms=round(duracao * 1000, 2),
                )

    @app.get("/metrics")
    def exposicao_metricas():
        return Response(generate_latest(metricas.registro), headers={"Content-Type": CONTENT_TYPE_LATEST})

    return app
