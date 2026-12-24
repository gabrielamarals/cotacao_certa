"""Cliente somente de leitura do observador local do laboratório."""

import hashlib
import math
from datetime import datetime, timedelta, timezone
from time import monotonic

import httpx

from incidentes import ErroIncidente
from normalizacao import normalizar_texto

URL_OBSERVADOR = "http://127.0.0.1:18081"
IDENTIDADE_LAB = "resolveai-v05"
JANELA_LOGS = timedelta(seconds=90)
VALIDADE_SONDA = timedelta(seconds=20)
LIMIAR_LATENCIA = 0.7


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _data(valor: str) -> datetime:
    data = datetime.fromisoformat(valor)
    if data.utcoffset() is None:
        raise ValueError("Horário sem fuso.")
    return data


def _numero(valor) -> bool:
    return type(valor) in (int, float) and math.isfinite(valor)


class InfraestruturaReal:
    id = "LAB-REAL"
    servicos = ("erp", "banco_erp")

    def __init__(self, cliente: httpx.Client | None = None):
        self.cliente = cliente
        self.prazo: float | None = None

    @property
    def instante(self) -> str:
        return _agora().isoformat()

    @staticmethod
    def resolver_servico(servico: str) -> str:
        nome = normalizar_texto(servico)
        if nome in {"erp", "sistema de gestao", "sistema erp"}:
            return "erp"
        if nome in {"banco_erp", "banco erp", "banco", "banco de dados", "postgres", "postgresql"}:
            return "banco_erp"
        raise ErroIncidente(
            "servico_sem_monitoramento", f"'{servico}' não possui monitoramento real neste laboratório.",
            servicos_disponiveis=list(InfraestruturaReal.servicos),
        )

    def _consultar(self, rota: str, **parametros) -> dict:
        try:
            timeout = 5 if self.prazo is None else min(5, self.prazo - monotonic())
            if timeout <= 0:
                raise ErroIncidente("limite_tempo", "O orçamento da investigação terminou.")
            if self.cliente is None:
                with httpx.Client(base_url=URL_OBSERVADOR, timeout=timeout, trust_env=False,
                                  follow_redirects=False) as cliente:
                    resposta = cliente.get(rota, params=parametros)
            else:
                resposta = self.cliente.get(rota, params=parametros, timeout=timeout)
            resposta.raise_for_status()
            dados = resposta.json()
            if not isinstance(dados, dict) or dados.get("laboratorio") != IDENTIDADE_LAB:
                raise ValueError("Identidade do observador inválida.")
            return dados
        except (httpx.HTTPError, ValueError) as erro:
            raise ErroIncidente("monitoramento_indisponivel", "Não foi possível obter evidências do observador local.") from erro

    def _status(self, codigo: str, dados: dict) -> dict:
        estado = "sem_dados"
        horario = self.instante
        detalhe = {}
        try:
            amostra = dados["servicos"][codigo]
            momento = _data(amostra["observado_em"])
            if amostra["atual"] is True and timedelta(0) <= _agora() - momento <= VALIDADE_SONDA:
                horario = momento.isoformat()
                if codigo == "banco_erp":
                    estado = {"disponivel": "operacional", "indisponivel": "indisponivel"}.get(amostra["estado"], "sem_dados")
                else:
                    http = amostra.get("status_http")
                    duracao = amostra.get("duracao_ms")
                    if type(http) is int and _numero(duracao) and duracao >= 0:
                        detalhe = {"status_http": http, "duracao_ms": duracao}
                        estado = "operacional" if 200 <= http < 300 and duracao < LIMIAR_LATENCIA * 1000 else "instavel"
                    elif amostra.get("estado") == "indisponivel":
                        estado = "indisponivel"
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        return {"id": f"STS-LIVE-{codigo.upper()}", "tipo": "status", "servico": codigo,
                "status": estado, "horario": horario, "fonte": "sonda-observador", **detalhe}

    def consultar_status_servico(self, servico: str) -> dict:
        todos = normalizar_texto(servico) == "todos"
        codigos = self.servicos if todos else (self.resolver_servico(servico),)
        dados = self._consultar("/estado")
        evidencias = [self._status(codigo, dados) for codigo in codigos]
        return {"ok": True, "evidencias": evidencias, **({} if todos else {
            "servico": codigos[0], "status": evidencias[0]["status"],
        })}

    def consultar_dependencias(self, servico: str) -> dict:
        codigo = self.resolver_servico(servico)
        dependencias = ["banco_erp"] if codigo == "erp" else []
        # A topologia é conhecida do Compose. Use a consulta pública de status para
        # preservar a mesma fonte de evidências no transporte HTTP ou MCP.
        status = self.consultar_status_servico("todos" if dependencias else codigo)
        por_servico = {e["servico"]: e for e in status["evidencias"]}
        evidencias = [por_servico[codigo]]
        for dependencia in dependencias:
            evidencias.append({"id": "DEP-LIVE-ERP-BANCO", "tipo": "dependencia", "servico": codigo,
                               "depende_de": dependencia, "horario": self.instante, "fonte": "topologia-compose"})
            evidencias.append(por_servico[dependencia])
        return {"ok": True, "servico": codigo, "dependencias": dependencias, "evidencias": evidencias}

    def consultar_logs(self, servico: str) -> dict:
        codigo = self.resolver_servico(servico)
        desde = _agora() - JANELA_LOGS
        dados = self._consultar("/logs", limite=100, desde=desde.isoformat())
        evidencias = []
        por_evento = {}
        eventos = {"DB_OPERATION_FAILED"} if codigo == "banco_erp" else {
            "HTTP_REQUEST", "HTTP_INTERNAL_ERROR", "HTTP_UNEXPECTED_ERROR", "APPLICATION_PROCESSING_SLOW",
        }
        if not isinstance(dados.get("logs"), list):
            raise ErroIncidente("monitoramento_invalido", "O observador não retornou uma lista de logs.")
        for log in dados["logs"]:
            try:
                evento, horario = log["evento"], _data(log["timestamp"])
                if evento not in eventos or not desde <= horario <= _agora() or log.get("servico") != "erp":
                    continue
                if evento == "DB_OPERATION_FAILED" and log.get("operacao") != "listar_pedidos":
                    continue
                if evento == "HTTP_REQUEST" and log.get("rota") != "/pedidos":
                    continue
                if por_evento.get(evento, 0) >= 2:
                    continue
                identificador = hashlib.sha256(f"{evento}:{horario}:{log.get('request_id')}".encode()).hexdigest()[:16]
                if evento == "DB_OPERATION_FAILED":
                    mensagem = "ERP registrou falha na operação de consulta ao PostgreSQL."
                elif evento == "HTTP_INTERNAL_ERROR" or evento == "HTTP_UNEXPECTED_ERROR":
                    mensagem = f"ERP registrou erro interno: {evento}."
                else:
                    duracao = log.get("duracao_ms")
                    if not _numero(duracao) or duracao < 0:
                        continue
                    mensagem = f"{evento}: {duracao} ms" + (f", HTTP {log.get('status_http')}" if evento == "HTTP_REQUEST" else "")
                evidencias.append({"id": f"LOG-LIVE-{identificador}", "tipo": "log", "servico": codigo,
                                   "horario": horario.isoformat(), "codigo": evento, "mensagem": mensagem,
                                   "fonte": "erp-jsonl", "request_id": log.get("request_id")})
                por_evento[evento] = por_evento.get(evento, 0) + 1
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        return {"ok": True, "servico": codigo, "evidencias": evidencias,
                "mensagem": "Logs recentes do ERP, incluindo falhas de acesso ao banco."}

    def consultar_metricas(self, servico: str) -> dict:
        codigo = self.resolver_servico(servico)
        dados = self._consultar("/metricas", janela=30)
        try:
            amostras = {item["nome"]: item for item in dados["metricas"]}
            metricas = {nome: item["valor"] for nome, item in amostras.items()}
        except (KeyError, TypeError):
            raise ErroIncidente("monitoramento_invalido", "O observador não retornou métricas válidas.") from None
        grupo = "erp" if codigo == "erp" else "postgres"
        momento = metricas.get(f"sonda_{grupo}_observado_em_unix")
        evidencias = []
        try:
            if not _numero(momento) or metricas.get("observador_scrape_up") != 1:
                raise ValueError
            data = datetime.fromtimestamp(momento, timezone.utc)
            if not timedelta(0) <= _agora() - data <= VALIDADE_SONDA:
                raise ValueError
        except (ValueError, OverflowError, OSError):
            return {"ok": True, "servico": codigo, "evidencias": [], "mensagem": "Sem métricas atuais da sonda."}

        catalogo = {"sonda_erp_status_http": "codigo_http", "sonda_erp_duracao_seg": "segundos"} if codigo == "erp" else {"sonda_postgres_up": "booleano"}
        if codigo == "erp" and metricas.get("erp_scrape_up") == 1:
            catalogo.update({"erp_latencia_p95_seg": "segundos", "processamento_p95_seg": "segundos", "taxa_erros_5xx_pct": "percentual"})
        if codigo == "banco_erp" and metricas.get("erp_scrape_up") == 1:
            catalogo["banco_latencia_p95_seg"] = "segundos"
        for nome, unidade in catalogo.items():
            valor = metricas.get(nome)
            if not _numero(valor) or valor < 0:
                continue
            sonda = nome.startswith("sonda_")
            horario = data
            if not sonda:
                try:
                    horario = _data(amostras[nome]["avaliado_em"])
                    if not timedelta(0) <= _agora() - horario <= VALIDADE_SONDA:
                        continue
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
            evidencias.append({"id": f"MET-LIVE-{nome.upper()}", "tipo": "metrica", "servico": codigo,
                               "nome": nome, "valor": valor, "unidade": unidade, "horario": horario.isoformat(),
                               "fonte": "prometheus-sonda" if sonda else "prometheus-erp",
                               **({} if sonda else {"janela_segundos": 30})})
        return {"ok": True, "servico": codigo, "evidencias": evidencias,
                "mensagem": "Métricas coletadas pelo Prometheus; indicadores de janela cobrem os últimos 30 segundos."}

    def consultar_alteracoes_recentes(self, servico: str) -> dict:
        return {"ok": True, "servico": self.resolver_servico(servico), "evidencias": [],
                "mensagem": "O laboratório real não possui fonte de histórico de alterações."}

    def buscar_incidentes_semelhantes(self, consulta: str) -> dict:
        return {"ok": True, "evidencias": [], "mensagem": "Não há histórico de incidentes reais monitorados indexado."}
