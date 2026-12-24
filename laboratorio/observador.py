"""Observador somente de leitura da infraestrutura do laboratório."""

import math
import os
import threading
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from prometheus_client import CollectorRegistry, Gauge, generate_latest, CONTENT_TYPE_LATEST

from laboratorio.banco import SondaPostgres
from laboratorio.erp import IDENTIDADE_LAB
from laboratorio.telemetria import MAX_LOGS, agora_utc, diretorio_logs_padrao, ler_eventos

INTERVALO_SONDAS = 5
VALIDADE_SONDAS = 20
# A conexão PostgreSQL pode tentar mais de um endereço antes de o ERP responder 503.
TIMEOUT_HTTP_ERP = 7


class SondasInfraestrutura:
    """Consulta o ERP pelo HTTP e o PostgreSQL com uma identidade independente."""

    def __init__(self, cliente_erp: httpx.Client, postgres: SondaPostgres):
        self.cliente_erp = cliente_erp
        self.postgres = postgres
        self.registro = CollectorRegistry()
        self._lock = threading.Lock()
        self._amostras = {"erp": None, "banco_erp": None}
        self._parar = threading.Event()
        self._thread = None

        self.status_http = Gauge(
            "lab_erp_probe_http_status", "Código HTTP da sonda ERP; zero indica ausência de resposta válida.",
            registry=self.registro,
        )
        self.duracao_http = Gauge(
            "lab_erp_probe_duration_seconds", "Duração medida pelo observador.",
            registry=self.registro,
        )
        self.erp_observado_em = Gauge(
            "lab_erp_probe_timestamp_seconds", "Horário Unix da última sonda ERP.",
            registry=self.registro,
        )
        self.postgres_up = Gauge(
            "lab_postgres_up", "Resultado da sonda PostgreSQL independente.",
            registry=self.registro,
        )
        self.postgres_observado_em = Gauge(
            "lab_postgres_probe_timestamp_seconds", "Horário Unix da última sonda PostgreSQL.",
            registry=self.registro,
        )

    def executar_uma_vez(self) -> None:
        try:
            self.postgres.verificar()
            estado_banco = "disponivel"
        except psycopg.Error:
            estado_banco = "indisponivel"
        momento_banco = time.time()
        self.postgres_up.set(int(estado_banco == "disponivel"))
        self.postgres_observado_em.set(momento_banco)
        with self._lock:
            self._amostras["banco_erp"] = {
                "estado": estado_banco, "observado_em": agora_utc(), "timestamp_unix": momento_banco,
            }

        inicio = time.perf_counter()
        try:
            resposta = self.cliente_erp.get("/pedidos")
            if resposta.headers.get("X-ResolveAI-Lab") != IDENTIDADE_LAB:
                status = None
                estado_erp = "sem_dados"
            else:
                status = resposta.status_code
                estado_erp = "disponivel" if 200 <= status < 300 else "degradado"
        except httpx.RequestError:
            status = None
            estado_erp = "indisponivel"

        duracao = time.perf_counter() - inicio
        momento_erp = time.time()
        self.status_http.set(status or 0)
        self.duracao_http.set(duracao)
        self.erp_observado_em.set(momento_erp)
        with self._lock:
            self._amostras["erp"] = {
                "estado": estado_erp, "status_http": status, "duracao_ms": round(duracao * 1000, 2),
                "observado_em": agora_utc(), "timestamp_unix": momento_erp,
            }

    def _loop(self) -> None:
        while not self._parar.is_set():
            self.executar_uma_vez()
            self._parar.wait(INTERVALO_SONDAS)

    def iniciar(self) -> None:
        self._parar.clear()
        self._thread = threading.Thread(target=self._loop, name="sondas-laboratorio", daemon=True)
        self._thread.start()

    def fechar(self) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=8)
        self.cliente_erp.close()

    def estado(self) -> dict:
        with self._lock:
            amostras = deepcopy(self._amostras)
        momento = time.time()
        for nome, amostra in amostras.items():
            if amostra is None:
                amostras[nome] = {"estado": "sem_dados", "atual": False}
            else:
                amostra["atual"] = 0 <= momento - amostra["timestamp_unix"] <= VALIDADE_SONDAS
                if not amostra["atual"]:
                    amostra["estado"] = "sem_dados"
        return {"laboratorio": IDENTIDADE_LAB, "servicos": amostras}


class ErroMonitoramento(Exception):
    pass


class ConsultasPrometheus:
    """Executa apenas consultas PromQL definidas no código."""

    def __init__(self, cliente: httpx.Client):
        self.cliente = cliente

    @staticmethod
    def _catalogo(janela: int) -> dict[str, tuple[str, str]]:
        if not 15 <= janela <= 300:
            raise ValueError("A janela deve estar entre 15 e 300 segundos.")
        intervalo = f"{janela}s"
        pedidos = 'erp_http_requests_total{rota="/pedidos"}'
        falhas = 'erp_http_requests_total{rota="/pedidos",status=~"5.."}'
        return {
            "erp_scrape_up": ('up{job="erp"}', "booleano"),
            "observador_scrape_up": ('up{job="observador"}', "booleano"),
            "pedidos_200_total": ('sum(erp_http_requests_total{rota="/pedidos",status="200"})', "requisicoes"),
            "pedidos_500_total": ('sum(erp_http_requests_total{rota="/pedidos",status="500"})', "requisicoes"),
            "pedidos_503_total": ('sum(erp_http_requests_total{rota="/pedidos",status="503"})', "requisicoes"),
            "pedidos_na_janela": (f"sum(increase({pedidos}[{intervalo}]))", "requisicoes_estimadas"),
            "taxa_erros_5xx_pct": (
                f"100 * (sum(rate({falhas}[{intervalo}])) or vector(0)) / sum(rate({pedidos}[{intervalo}]))",
                "percentual",
            ),
            "erp_latencia_p95_seg": (
                f'histogram_quantile(0.95, sum by (le) (rate(erp_http_request_duration_seconds_bucket{{rota="/pedidos"}}[{intervalo}])))',
                "segundos",
            ),
            "banco_latencia_p95_seg": (
                f'histogram_quantile(0.95, sum by (le) (rate(erp_db_query_duration_seconds_bucket{{operacao="listar_pedidos"}}[{intervalo}])))',
                "segundos",
            ),
            "processamento_p95_seg": (
                f"histogram_quantile(0.95, sum by (le) (rate(erp_application_processing_seconds_bucket[{intervalo}])))",
                "segundos",
            ),
            "erp_db_up": ("erp_db_up", "booleano"),
            "erp_db_observado_em_unix": ("erp_db_last_observation_timestamp_seconds", "unix_segundos"),
            "sonda_erp_status_http": ("lab_erp_probe_http_status", "codigo_http"),
            "sonda_erp_duracao_seg": ("lab_erp_probe_duration_seconds", "segundos"),
            "sonda_erp_observado_em_unix": ("lab_erp_probe_timestamp_seconds", "unix_segundos"),
            "sonda_postgres_up": ("lab_postgres_up", "booleano"),
            "sonda_postgres_observado_em_unix": ("lab_postgres_probe_timestamp_seconds", "unix_segundos"),
        }

    def consultar(self, janela: int) -> dict:
        metricas = []
        for nome, (consulta, unidade) in self._catalogo(janela).items():
            try:
                resposta = self.cliente.get("/api/v1/query", params={"query": consulta})
                resposta.raise_for_status()
                dados = resposta.json()
                if dados.get("status") != "success" or dados["data"]["resultType"] != "vector":
                    raise ErroMonitoramento("Resposta de métricas inválida.")
                resultados = dados["data"]["result"]
                if len(resultados) > 1:
                    raise ErroMonitoramento("A consulta retornou mais de uma série.")
                valor, avaliado_em = None, None
                if resultados:
                    timestamp, valor_texto = resultados[0]["value"]
                    valor = float(valor_texto)
                    if not math.isfinite(valor):
                        valor = None
                    avaliado_em = datetime.fromtimestamp(float(timestamp), timezone.utc).isoformat()
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError) as erro:
                raise ErroMonitoramento("Não foi possível consultar o Prometheus.") from erro

            metricas.append({
                "nome": nome, "valor": valor, "unidade": unidade, "avaliado_em": avaliado_em,
            })

        return {
            "laboratorio": IDENTIDADE_LAB, "fonte": "prometheus",
            "janela_segundos": janela, "consultado_em": agora_utc(), "metricas": metricas,
        }

    def fechar(self) -> None:
        self.cliente.close()


def criar_app(
    sondas: SondasInfraestrutura | None = None,
    prometheus: ConsultasPrometheus | None = None,
    diretorio_logs: Path | None = None, *, executar_sondas: bool = True,
) -> FastAPI:
    if sondas is None:
        sondas = SondasInfraestrutura(
            httpx.Client(base_url=os.environ.get("ERP_URL", "http://erp:8000"),
                         timeout=TIMEOUT_HTTP_ERP, follow_redirects=False, trust_env=False),
            SondaPostgres(),
        )
    if prometheus is None:
        prometheus = ConsultasPrometheus(httpx.Client(
            base_url=os.environ.get("PROMETHEUS_URL", "http://prometheus:9090"),
            timeout=3, follow_redirects=False, trust_env=False,
        ))
    pasta_logs = diretorio_logs if diretorio_logs is not None else diretorio_logs_padrao()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if executar_sondas:
            sondas.iniciar()
        try:
            yield
        finally:
            sondas.fechar()
            prometheus.fechar()

    app = FastAPI(title="Observador do laboratório", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health/live")
    def liveness():
        return {"status": "ok", "servico": "observador", "laboratorio": IDENTIDADE_LAB}

    @app.get("/estado")
    def estado():
        return sondas.estado()

    @app.get("/logs")
    def logs(
        limite: int = Query(default=30, ge=1, le=MAX_LOGS),
        evento: str | None = Query(default=None, max_length=80),
        desde: datetime | None = None,
    ):
        try:
            eventos = ler_eventos(pasta_logs, limite, evento, desde)
        except ValueError as erro:
            raise HTTPException(status_code=422, detail=str(erro)) from erro
        except OSError as erro:
            raise HTTPException(status_code=503, detail="Não foi possível consultar os logs.") from erro
        return {"laboratorio": IDENTIDADE_LAB, "fonte": "erp", "consultado_em": agora_utc(), "logs": eventos}

    @app.get("/metricas")
    def metricas(janela: int = Query(default=30, ge=15, le=300)):
        try:
            return prometheus.consultar(janela)
        except ErroMonitoramento as erro:
            raise HTTPException(status_code=503, detail=str(erro)) from erro

    @app.get("/metrics")
    def exposicao_metricas():
        return Response(generate_latest(sondas.registro),
                        headers={"Content-Type": CONTENT_TYPE_LATEST})

    return app
