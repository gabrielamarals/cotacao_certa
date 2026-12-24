"""Contrato fechado de leitura do laboratório V0.7, independente do modelo."""
import math
import re
from datetime import timedelta

from incidentes import ErroIncidente
from infraestrutura_real import _agora, _data, JANELA_LOGS, VALIDADE_SONDA

SERVIDOR = "resolveai-laboratorio"
DESCRICOES = {
    "consultar_status_servico": "Consulta sondas atuais do ERP e PostgreSQL.",
    "consultar_logs": "Consulta eventos recentes do ERP e operações no PostgreSQL.",
    "consultar_metricas": "Consulta métricas atuais das sondas e Prometheus.",
}
SERVICOS = ("erp", "banco_erp")
CODIGOS_LOG = {
    "erp": {"HTTP_REQUEST", "HTTP_INTERNAL_ERROR", "HTTP_UNEXPECTED_ERROR", "APPLICATION_PROCESSING_SLOW"},
    "banco_erp": {"DB_OPERATION_FAILED"},
}
METRICAS = {
    "erp": {
        "sonda_erp_status_http": "codigo_http", "sonda_erp_duracao_seg": "segundos",
        "erp_latencia_p95_seg": "segundos", "processamento_p95_seg": "segundos",
        "taxa_erros_5xx_pct": "percentual",
    },
    "banco_erp": {"sonda_postgres_up": "booleano", "banco_latencia_p95_seg": "segundos"},
}


def esquema(nome):
    servicos = [*SERVICOS, "todos"] if nome == "consultar_status_servico" else list(SERVICOS)
    return {"type": "object", "properties": {"servico": {"type": "string", "enum": servicos}},
            "required": ["servico"], "additionalProperties": False}


def validar_argumentos(nome, argumentos):
    if nome not in DESCRICOES:
        raise ErroIncidente("ferramenta_desconhecida", "Ferramenta MCP fora do catálogo de leitura.")
    if (not isinstance(argumentos, dict) or set(argumentos) != {"servico"}
            or argumentos["servico"] not in esquema(nome)["properties"]["servico"]["enum"]):
        raise ErroIncidente("argumentos_invalidos", "Informe somente um serviço permitido pelo catálogo MCP.")


def _exigir(condicao):
    if not condicao:
        raise ValueError("Contrato de evidência inválido.")


def _texto(valor, limite):
    return isinstance(valor, str) and 0 < len(valor) <= limite and valor.isprintable()


def _numero(valor):
    return type(valor) in (int, float) and math.isfinite(valor) and valor >= 0


def validar_resultado(nome, servico, dados):
    """Revalida conteúdo, origem declarada, identidade, escopo e atualidade no cliente.

    O subprocesso local é confiável quanto à autoria, mas seu retorno não é
    aceito como evidência apenas por ser JSON válido.
    """
    try:
        validar_argumentos(nome, {"servico": servico})
        _exigir(isinstance(dados, dict) and dados.get("ok") is True)
        tipo = {"consultar_status_servico": "status", "consultar_logs": "log",
                "consultar_metricas": "metrica"}[nome]
        todos = servico == "todos"
        chaves = {"ok", "evidencias"} | (set() if todos else {"servico"})
        if tipo == "status" and not todos:
            chaves.add("status")
        elif tipo != "status":
            chaves.add("mensagem")
        _exigir(set(dados) == chaves and (todos or dados["servico"] == servico))
        if tipo != "status":
            _exigir(_texto(dados["mensagem"], 300))
        evidencias = dados["evidencias"]
        _exigir(isinstance(evidencias, list) and len(evidencias) <= 10)
        ids = set()
        for e in evidencias:
            _exigir(isinstance(e, dict))
            base = {"id", "tipo", "servico", "horario", "fonte"}
            _exigir(base <= e.keys() and e["tipo"] == tipo)
            s = e["servico"]
            _exigir(s in SERVICOS and (todos or s == servico))
            _exigir(_texto(e["id"], 100) and e["id"] not in ids)
            ids.add(e["id"])
            idade = _agora() - _data(e["horario"])
            _exigir(timedelta(0) <= idade <= (JANELA_LOGS if tipo == "log" else VALIDADE_SONDA))
            if tipo == "status":
                detalhe = {"status_http", "duracao_ms"}
                _exigir(set(e) in (base | {"status"}, base | {"status"} | detalhe))
                _exigir(e["fonte"] == "sonda-observador" and e["id"] == f"STS-LIVE-{s.upper()}")
                _exigir(e["status"] in ("operacional", "instavel", "indisponivel", "sem_dados"))
                if detalhe <= e.keys():
                    _exigir(s == "erp" and type(e["status_http"]) is int
                            and 100 <= e["status_http"] <= 599 and _numero(e["duracao_ms"]))
                    esperado = "operacional" if 200 <= e["status_http"] < 300 and e["duracao_ms"] < 700 else "instavel"
                    _exigir(e["status"] == esperado)
                else:
                    _exigir(s == "banco_erp" or e["status"] in ("indisponivel", "sem_dados"))
            elif tipo == "log":
                _exigir(set(e) == base | {"codigo", "mensagem", "request_id"})
                _exigir(e["fonte"] == "erp-jsonl" and re.fullmatch(r"LOG-LIVE-[0-9a-f]{16}", e["id"]))
                _exigir(e["codigo"] in CODIGOS_LOG[s] and _texto(e["mensagem"], 500))
                _exigir(e["request_id"] is None or _texto(e["request_id"], 128))
            else:
                metrica = e["nome"]
                sonda = metrica.startswith("sonda_")
                _exigir(set(e) == base | {"nome", "valor", "unidade"} | (set() if sonda else {"janela_segundos"}))
                _exigir(metrica in METRICAS[s] and e["unidade"] == METRICAS[s][metrica])
                _exigir(e["id"] == f"MET-LIVE-{metrica.upper()}" and _numero(e["valor"]))
                _exigir(e["fonte"] == ("prometheus-sonda" if sonda else "prometheus-erp"))
                _exigir(sonda or e["janela_segundos"] == 30)
                if e["unidade"] == "booleano":
                    _exigir(e["valor"] in (0, 1))
                elif e["unidade"] == "percentual":
                    _exigir(e["valor"] <= 100)
                elif e["unidade"] == "codigo_http":
                    _exigir(e["valor"] == 0 or (100 <= e["valor"] <= 599 and e["valor"] % 1 == 0))
        if tipo == "status":
            _exigir(ids == {f"STS-LIVE-{s.upper()}" for s in (SERVICOS if todos else (servico,))})
            _exigir(todos or dados["status"] == evidencias[0]["status"])
        return dados
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, ErroIncidente):
        raise ErroIncidente("monitoramento_invalido", "Resposta MCP incompatível com o contrato de evidências.") from None
