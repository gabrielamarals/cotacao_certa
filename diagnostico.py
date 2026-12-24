"""Validação de hipóteses fundamentada exclusivamente nas observações coletadas."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JANELA_ATUAL = timedelta(minutes=30)
JANELA_CORRELACAO = timedelta(minutes=10)


@dataclass(frozen=True)
class RegraCausa:
    descricao: str
    codigo_log: str
    metrica: str
    limite: float
    minimo: bool = False
    exato: bool = False
    dependencia_saudavel: str | None = None
    status_http: int | None = None
    servico_esperado: str | None = None

    def metrica_confirma(self, valor: float) -> bool:
        if self.exato:
            return valor == self.limite
        return valor <= self.limite if self.minimo else valor >= self.limite


REGRAS = {
    "certificado_expirado": RegraCausa("Certificado fora da validade", "CERTIFICADO_EXPIRADO", "taxa_falha_tls", 20),
    "limite_sessoes": RegraCausa("Limite de sessões atingido", "LIMITE_SESSOES", "utilizacao_sessoes", 98),
    "erro_perfil_vpn": RegraCausa("Perfil VPN incompatível", "PERFIL_INVALIDO", "taxa_falha_perfil", 50),
    "pool_esgotado": RegraCausa("Pool de conexões esgotado", "POOL_ESGOTADO", "utilizacao_pool", 95),
    "deploy_incompativel": RegraCausa("Versão da aplicação incompatível", "VERSAO_INCOMPATIVEL", "taxa_erros_aplicacao", 20),
    "fila_processamento": RegraCausa("Fila de processamento saturada", "FILA_PROCESSAMENTO_ESGOTADA", "fila_processamento", 200),
    "link_indisponivel": RegraCausa("Link de rede indisponível", "LINK_DOWN", "disponibilidade_link", 0, True),
    "perda_pacotes": RegraCausa("Perda de pacotes elevada", "PERDA_PACOTES_ELEVADA", "perda_pacotes", 10),
    "saturacao_link": RegraCausa("Capacidade do link saturada", "LINK_SATURADO", "utilizacao_link", 90),
    "fila_smtp": RegraCausa("Fila SMTP saturada", "FILA_SMTP_ESGOTADA", "fila_smtp", 500),
    "cota_armazenamento": RegraCausa("Cota de armazenamento esgotada", "COTA_ESGOTADA", "utilizacao_armazenamento", 98),
    "falha_autenticacao": RegraCausa("Provedor de identidade indisponível", "PROVEDOR_AUTENTICACAO_INDISPONIVEL", "taxa_falha_login", 50),
    "falha_dns": RegraCausa("Resolvedor DNS indisponível", "RESOLVEDOR_INDISPONIVEL", "taxa_falha_dns", 50),
}
REGRAS_REAIS = {
    "banco_erp_indisponivel": RegraCausa("PostgreSQL indisponível para a aplicação", "DB_OPERATION_FAILED", "sonda_postgres_up", 0, exato=True, servico_esperado="banco_erp"),
    "processamento_lento_erp": RegraCausa("Processamento da aplicação ERP com latência elevada", "APPLICATION_PROCESSING_SLOW", "sonda_erp_duracao_seg", 0.7, dependencia_saudavel="banco_erp", status_http=200, servico_esperado="erp"),
    "erro_http_erp": RegraCausa("Falha interna na aplicação ERP", "HTTP_INTERNAL_ERROR", "sonda_erp_status_http", 500, exato=True, dependencia_saudavel="banco_erp", status_http=500, servico_esperado="erp"),
}
JANELA_ATUAL_REAL = timedelta(seconds=60)
JANELA_CORRELACAO_REAL = timedelta(seconds=30)
DEGRADADOS = {"instavel", "indisponivel"}
ACOES = {
    "coletar_logs": "Coletar logs adicionais dos componentes afetados.",
    "coletar_metricas": "Coletar métricas atuais dos componentes afetados.",
    "verificar_dependencias": "Verificar as dependências dos serviços afetados.",
    "comparar_alteracoes": "Comparar as alterações com os horários do incidente.",
    "pedir_detalhes": "Pedir horário, escopo e mensagens de erro ao solicitante.",
    "encaminhar_n2": "Encaminhar as evidências à equipe responsável para análise.",
    "acompanhar": "Acompanhar a evolução dos indicadores e do incidente.",
}


class HipoteseProposta(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    codigo: str = Field(min_length=1, max_length=60)
    servico: str = Field(min_length=1, max_length=60)
    evidencias: list[str] = Field(max_length=12)


class PropostaDiagnostico(BaseModel):
    """Sugestões do modelo, sem campo de causa raiz confirmada."""

    model_config = ConfigDict(extra="forbid", strict=True)
    hipoteses: list[HipoteseProposta] = Field(max_length=8)
    proximos_passos: list[Literal[
        "coletar_logs", "coletar_metricas", "verificar_dependencias",
        "comparar_alteracoes", "pedir_detalhes", "encaminhar_n2", "acompanhar",
    ]] = Field(max_length=5)


@dataclass
class ResultadoDiagnostico:
    diagnostico: dict
    referencias_invalidas: list[str]


def _horario(evidencia: dict) -> datetime:
    return datetime.fromisoformat(evidencia["horario"])


def _atual(evidencia: dict, instante: datetime, janela: timedelta) -> bool:
    return timedelta(0) <= instante - _horario(evidencia) <= janela


def _cobertura(raiz: str, afetados: set[str], dependencias: list[dict]) -> list[str] | None:
    """Retorna apenas as arestas observadas que ligam os afetados à raiz."""
    caminhos = {raiz: []}
    while True:
        anterior = len(caminhos)
        for dep in dependencias:
            if dep["depende_de"] in caminhos and dep["servico"] not in caminhos:
                caminhos[dep["servico"]] = [dep["id"], *caminhos[dep["depende_de"]]]
        if anterior == len(caminhos):
            break
    if not afetados.issubset(caminhos):
        return None
    return list(dict.fromkeys(aresta for servico in sorted(afetados) for aresta in caminhos[servico]))


def _avaliar_hipotese(
    codigo: str, servico: str, evidencias: list[dict], instante: datetime,
    estados: dict[str, dict], afetados: set[str], dependencias: list[dict],
    regra: RegraCausa, janela: timedelta, janela_correlacao: timedelta,
) -> dict:
    logs = [
        e for e in evidencias if e["tipo"] == "log" and e["servico"] == servico
        and e["codigo"] == regra.codigo_log and _atual(e, instante, janela)
    ]
    metricas = [
        e for e in evidencias if e["tipo"] == "metrica" and e["servico"] == servico
        and e["nome"] == regra.metrica and _atual(e, instante, janela)
    ]
    mais_recente = max((_horario(m) for m in metricas), default=None)
    atuais = [m for m in metricas if _horario(m) == mais_recente]
    favoraveis_metricas = [m for m in atuais if regra.metrica_confirma(m["valor"])]
    divergentes = [m for m in atuais if not regra.metrica_confirma(m["valor"])]
    conflito = bool(favoraveis_metricas and divergentes)
    estado = estados.get(servico)
    favoraveis = [e["id"] for e in logs]
    contrarias = []
    favoraveis.extend(m["id"] for m in favoraveis_metricas)
    contrarias.extend(m["id"] for m in divergentes)
    if estado:
        if regra.status_http is not None and estado.get("status_http") is not None and estado["status_http"] != regra.status_http:
            contrarias.append(estado["id"])
        elif estado["status"] in DEGRADADOS:
            favoraveis.append(estado["id"])
        elif estado["status"] == "operacional":
            contrarias.append(estado["id"])

    # Exige que o alerta direto e a medida independente ocorram na mesma janela.
    correlacao = any(
        abs(_horario(log) - _horario(metrica)) <= janela_correlacao
        and log["fonte"] != metrica["fonte"] for log in logs for metrica in favoraveis_metricas
    )
    caminho = _cobertura(servico, afetados, dependencias)
    dependencia = estados.get(regra.dependencia_saudavel) if regra.dependencia_saudavel else None
    dependencia_ok = not regra.dependencia_saudavel or (
        dependencia is not None and dependencia["status"] == "operacional"
        and any(dep["servico"] == servico and dep["depende_de"] == regra.dependencia_saudavel for dep in dependencias)
    )
    if dependencia and dependencia["status"] in DEGRADADOS:
        contrarias.append(dependencia["id"])
    if conflito:
        classificacao = "inconclusiva"
    elif contrarias:
        classificacao = "refutada"
    elif (
        correlacao and favoraveis_metricas
        and estado and estado["status"] in DEGRADADOS
        and (regra.status_http is None or estado.get("status_http") == regra.status_http)
        and caminho is not None and dependencia_ok
    ):
        classificacao = "confirmada"
        favoraveis.extend(caminho)
        favoraveis.extend(estados[afetado]["id"] for afetado in sorted(afetados) if afetado != servico)
        if dependencia:
            favoraveis.append(dependencia["id"])
            favoraveis.extend(dep["id"] for dep in dependencias if dep["servico"] == servico and dep["depende_de"] == regra.dependencia_saudavel)
    elif logs or favoraveis_metricas:
        classificacao = "provavel"
    else:
        classificacao = "inconclusiva"

    return {
        "codigo": codigo, "servico": servico, "descricao": regra.descricao,
        "classificacao": classificacao, "evidencias": list(dict.fromkeys(favoraveis)),
        "evidencias_contrarias": contrarias,
    }


def validar_diagnostico(
    relato: str, instante: str, observacoes: dict[str, dict], fontes: dict[str, dict],
    proposta: PropostaDiagnostico | None,
    *, real: bool = False,
) -> ResultadoDiagnostico:
    """Confirma causas somente por regras aplicadas à telemetria efetivamente observada."""
    agora = datetime.fromisoformat(instante)
    regras = REGRAS_REAIS if real else REGRAS
    janela = JANELA_ATUAL_REAL if real else JANELA_ATUAL
    janela_correlacao = JANELA_CORRELACAO_REAL if real else JANELA_CORRELACAO
    evidencias = list(observacoes.values())
    estados = {e["servico"]: e for e in evidencias if e["tipo"] == "status" and _atual(e, agora, janela)}
    afetados = {servico for servico, e in estados.items() if e["status"] in DEGRADADOS}
    dependencias = [e for e in evidencias if e["tipo"] == "dependencia" and _atual(e, agora, janela)]

    # Os códigos observados também geram hipóteses para que a síntese seja resiliente.
    candidatos = {
        (codigo, e["servico"])
        for e in evidencias if e["tipo"] == "log"
        for codigo, regra in regras.items() if regra.codigo_log == e["codigo"]
        and regra.servico_esperado in (None, e["servico"])
    }
    referencias_invalidas = []
    if proposta:
        servicos_observados = {e["servico"] for e in evidencias if "servico" in e}
        for item in proposta.hipoteses:
            invalidas = [ref for ref in item.evidencias if ref not in observacoes]
            if invalidas:
                referencias_invalidas.extend(invalidas)
            elif (item.codigo in regras and item.servico in servicos_observados
                  and regras[item.codigo].servico_esperado in (None, item.servico)):
                candidatos.add((item.codigo, item.servico))

    hipoteses = [
        _avaliar_hipotese(codigo, servico, evidencias, agora, estados, afetados, dependencias,
                          regras[codigo], janela, janela_correlacao)
        for codigo, servico in sorted(candidatos)
    ]
    confirmadas = [hipotese for hipotese in hipoteses if hipotese["classificacao"] == "confirmada"]
    causa = None
    if len(confirmadas) == 1:
        causa = dict(confirmadas[0])
    elif len(confirmadas) > 1:
        # Mais de uma origem corroborada impede atribuir uma causa raiz única.
        for hipotese in confirmadas:
            hipotese["classificacao"] = "provavel"

    passos = []
    if causa:
        passos.append({"acao": "encaminhar_n2", "descricao": ACOES["encaminhar_n2"], "evidencias": causa["evidencias"]})
    else:
        passos.append({"acao": "pedir_detalhes", "descricao": ACOES["pedir_detalhes"], "evidencias": []})
    for acao in proposta.proximos_passos if proposta else ("coletar_logs", "coletar_metricas"):
        if acao not in {passo["acao"] for passo in passos}:
            passos.append({"acao": acao, "descricao": ACOES[acao], "evidencias": []})
    if fontes:
        passos.append({
            "acao": "revisar_documentacao", "descricao": "Revisar os procedimentos nos trechos recuperados.",
            "evidencias": list(fontes),
        })
    else:
        passos.append({
            "acao": "documentacao_insuficiente",
            "descricao": "A documentação recuperada é insuficiente para recomendar um procedimento específico.",
            "evidencias": [],
        })

    diagnostico = {
        "ambiente": "real" if real else "simulado",
        "relato": relato,
        "problema_identificado": (
            "Degradação observada em: " + ", ".join(sorted(afetados))
            if afetados else "Impacto atual não confirmado pela telemetria coletada."
        ),
        "estado": "confirmada" if causa else "inconclusiva",
        "causa_raiz": causa,
        "hipoteses": hipoteses,
        "evidencias": evidencias,
        "servicos_afetados": sorted(afetados),
        "proximos_passos": passos,
        "fontes_rag": list(fontes.values()),
    }
    return ResultadoDiagnostico(diagnostico, sorted(set(referencias_invalidas)))


def formatar_diagnostico(diagnostico: dict) -> str:
    """Exibe dados validados e diferencia a observação da interpretação."""
    ambiente = "LABORATÓRIO REAL" if diagnostico.get("ambiente") == "real" else "AMBIENTE SIMULADO"
    linhas = [f"DIAGNÓSTICO N2 — {ambiente}", "", "Problema relatado", diagnostico["relato"],
              "", "Problema identificado", diagnostico["problema_identificado"], "",
              "Causa raiz"]
    causa = diagnostico["causa_raiz"]
    if causa:
        linhas.append(f"Confirmada pelas evidências: {causa['descricao']} em {causa['servico']} ({', '.join(causa['evidencias'])})")
    else:
        linhas.append("Inconclusiva: as evidências coletadas não permitem confirmar uma causa raiz única.")
    linhas.extend(["", "Hipóteses"])
    for h in diagnostico["hipoteses"]:
        linhas.append(f"- {h['descricao']} ({h['servico']}): {h['classificacao']} | evidências {', '.join(h['evidencias']) or 'nenhuma'}"
                      + (f" | contrárias {', '.join(h['evidencias_contrarias'])}" if h["evidencias_contrarias"] else ""))
    if not diagnostico["hipoteses"]:
        linhas.append("- Nenhuma hipótese sustentada por observação suficiente.")
    linhas.extend(["", "Fatos observados"])
    for e in diagnostico["evidencias"]:
        if e["tipo"] == "status":
            detalhe = e["status"]
            if "status_http" in e:
                detalhe += f"; HTTP {e['status_http']}, {e['duracao_ms']} ms"
        elif e["tipo"] == "metrica":
            detalhe = f"{e['nome']} = {e['valor']} {e['unidade']}"
        elif e["tipo"] == "dependencia":
            detalhe = f"depende de {e['depende_de']}"
        else:
            detalhe = e.get("mensagem") or e.get("descricao") or e.get("resumo") or e.get("sintomas")
        fonte = f" | fonte: {e['fonte']}" if diagnostico.get("ambiente") == "real" and e.get("fonte") else ""
        linhas.append(f"- [{e['id']}] {e['servico']}: {detalhe} ({e.get('horario', e.get('data', 'histórico'))}){fonte}")
    if not diagnostico["evidencias"]:
        linhas.append("- Nenhuma observação recuperada.")
    linhas.extend(["", "Serviços afetados", ", ".join(diagnostico["servicos_afetados"]) or "Nenhum confirmado.",
                   "", "Próximos passos recomendados"])
    linhas.extend(f"- {passo['descricao']}" for passo in diagnostico["proximos_passos"])
    if diagnostico["fontes_rag"]:
        linhas.extend(["", "Documentação recuperada"])
        linhas.extend(
            f"- [{fonte['id']}] {fonte['titulo']} — {fonte['secao']} ({fonte['caminho']})"
            for fonte in diagnostico["fontes_rag"]
        )
    return "\n".join(linhas)
