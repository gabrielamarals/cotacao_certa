"""Agent loop N2 com coleta adaptativa, orçamento e síntese estruturada."""

import json
from contextlib import closing
from dataclasses import dataclass
from time import monotonic, perf_counter
from uuid import uuid4
from typing import Literal

from httpx import RequestError, TimeoutException
from ollama import Client, Message, ResponseError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from diagnostico import PropostaDiagnostico, REGRAS, REGRAS_REAIS, validar_diagnostico
from embeddings import EmbeddingOllama
from tools import ExecutorFerramentas

MODELO = "qwen3:4b"
MAX_RODADAS_N2 = 8
MAX_CHAMADAS_N2 = 16
TEMPO_MAXIMO_N2 = 240

PROMPT_N2 = """
Você investiga incidentes N2 no laboratório simulado.
Escolha o serviço citado no relato. Para ele, proponha status, logs, métricas,
dependências e documentação, usando exatamente os nomes de ferramentas fornecidos.
Se houver uma dependência suspeita, investigue esse componente. Dados históricos
são pistas, não comprovação. Use lista vazia quando concluir. JSON apenas.
""".strip()
PROMPT_N2_REAL = """
Você investiga incidentes N2 no laboratório real. Apenas erp e banco_erp têm monitoramento.
Escolha o serviço citado no relato e proponha status, logs, métricas, dependências,
chamados e documentação com os nomes de ferramentas fornecidos. Se houver um componente
suspeito, investigue-o. Chamados e manuais são contexto; as sondas, logs e métricas são
as evidências atuais. Se o relato for de serviço não monitorado ou assunto fora do escopo,
use lista vazia. JSON apenas.
""".strip()


class ArgumentoServico(BaseModel):
    model_config = ConfigDict(extra="forbid")
    servico: str


class ArgumentoConsulta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consulta: str


class ArgumentoChamado(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_chamado: str


class ChamadaServico(BaseModel):
    nome: Literal[
        "consultar_status_servico", "consultar_logs", "consultar_metricas",
        "consultar_dependencias", "consultar_alteracoes_recentes", "buscar_chamados_abertos",
    ]
    argumentos: ArgumentoServico


class ChamadaConsulta(BaseModel):
    nome: Literal["buscar_documentacao", "buscar_incidentes_semelhantes"]
    argumentos: ArgumentoConsulta


class ChamadaChamado(BaseModel):
    nome: Literal["consultar_chamado"]
    argumentos: ArgumentoChamado


class PlanoConsultas(BaseModel):
    chamadas: list[ChamadaServico | ChamadaConsulta | ChamadaChamado] = Field(max_length=5)



@dataclass
class ResultadoInvestigacao:
    id: str
    cenario: str
    diagnostico: dict
    rodadas: int
    chamadas: list[dict]
    latencia_ms: float
    falhas: list[str]


def _chat(cliente, prazo: float, **kwargs):
    restante = prazo - monotonic()
    if restante <= 0:
        raise TimeoutError("Orçamento encerrado.")
    if cliente is not None:
        return cliente.chat(**kwargs)
    with closing(Client(host="http://127.0.0.1:11434", timeout=min(120, restante))) as local:
        return local.chat(**kwargs)


def _codigo_falha(erro: Exception) -> str:
    if isinstance(erro, (TimeoutError, TimeoutException)):
        return "limite_tempo"
    if isinstance(erro, (ConnectionError, RequestError, ResponseError)):
        return "ollama_indisponivel"
    return "resposta_invalida"


def investigar(
    relato: str, executor: ExecutorFerramentas, cliente=None, *,
    ao_executar_ferramenta=None, tempo_maximo: float = TEMPO_MAXIMO_N2,
) -> ResultadoInvestigacao:
    if executor.infraestrutura is None:
        raise ValueError("A investigação N2 exige uma fonte de infraestrutura.")
    if not relato.strip() or tempo_maximo <= 0:
        raise ValueError("Informe um relato e um orçamento de tempo positivo.")
    inicio = monotonic()
    prazo = inicio + tempo_maximo
    identificador = uuid4().hex
    infraestrutura = executor.infraestrutura
    real = executor.infraestrutura_real is not None
    regras = REGRAS_REAIS if real else REGRAS
    observacoes = {}
    fontes = {}
    chamadas = []
    falhas = []
    alvos = set()
    rodadas = 0
    proposta = None
    mensagens = [
        {"role": "system", "content": PROMPT_N2_REAL if real else PROMPT_N2},
        {"role": "user", "content": relato},
    ]
    provedor = executor.provedor_embeddings
    prazo_anterior = provedor.prazo if isinstance(provedor, EmbeddingOllama) else None
    if isinstance(provedor, EmbeddingOllama):
        provedor.prazo = prazo
    prazo_real_anterior = infraestrutura.prazo if real else None
    if real:
        infraestrutura.prazo = prazo
    lembrete_enviado = False

    def executar_chamada(nome, argumentos, origem):
        comeco = perf_counter()
        resultado = executor.executar(nome, argumentos, identificador)
        duracao = (perf_counter() - comeco) * 1000
        evidencias = resultado.get("evidencias", []) if resultado.get("ok") else []
        trechos = resultado.get("resultados", []) if nome == "buscar_documentacao" and resultado.get("ok") else []
        observacoes.update({e["id"]: e for e in evidencias})
        fontes.update({fonte["id"]: fonte for fonte in trechos})
        if origem.startswith("modelo"):
            if resultado.get("servico") in infraestrutura.servicos:
                alvos.add(resultado["servico"])
            if real and nome == "consultar_status_servico" and argumentos.get("servico") == "todos":
                alvos.update(e["servico"] for e in evidencias if e["tipo"] == "status")
            if resultado.get("codigo") == "servico_ambiguo":
                alvos.update(resultado.get("candidatos", []))
        chamadas.append({
            "ferramenta": nome, "argumentos": dict(argumentos), "origem": origem,
            "servico_resolvido": resultado.get("servico"),
            "ok": bool(resultado.get("ok")), "codigo": resultado.get("codigo", "ok"),
            "duracao_ms": round(duracao, 2), "evidencias": [e["id"] for e in evidencias + trechos],
        })
        if not resultado.get("ok"):
            falhas.append(f"ferramenta:{resultado.get('codigo', 'erro')}")
        if ao_executar_ferramenta:
            ao_executar_ferramenta(nome, argumentos, resultado)
        return resultado

    def ja_consultou(nome, servico=None):
        return any(
            c["ferramenta"] == nome and (servico is None or c["servico_resolvido"] == servico
                                        or c["argumentos"].get("servico") == servico)
            for c in chamadas
        )

    def proxima_lacuna():
        # Lacunas são derivadas das observações desta execução, nunca dos gabaritos.
        estados = {e["servico"]: e["status"] for e in observacoes.values() if e["tipo"] == "status"}
        afetados = {servico for servico, estado in estados.items() if estado in {"instavel", "indisponivel"}}
        envolvidos = sorted(alvos | afetados)
        if not envolvidos:
            return None
        if real and not ja_consultou("consultar_dependencias", "erp"):
            return "consultar_dependencias", {"servico": "erp"}
        for servico in envolvidos:
            if servico not in estados and not ja_consultou("consultar_status_servico", servico):
                return "consultar_status_servico", {"servico": servico}
            for ferramenta in ("consultar_logs", "consultar_metricas"):
                if not ja_consultou(ferramenta, servico):
                    return ferramenta, {"servico": servico}
        if not ja_consultou("buscar_documentacao"):
            consulta = ("ERP: " if real else ", ".join(sorted(alvos or afetados)) + ": ") + relato
            return "buscar_documentacao", {"consulta": consulta[:1200]}
        if real and not ja_consultou("buscar_chamados_abertos", "erp"):
            return "buscar_chamados_abertos", {"servico": "erp"}
        conclusao = validar_diagnostico(relato, infraestrutura.instante, observacoes, fontes, None, real=real)
        if conclusao.diagnostico["causa_raiz"]:
            return None
        for servico in envolvidos:
            if not ja_consultou("consultar_dependencias", servico):
                return "consultar_dependencias", {"servico": servico}
        for servico in sorted(alvos or afetados):
            if not ja_consultou("consultar_alteracoes_recentes", servico):
                return "consultar_alteracoes_recentes", {"servico": servico}
        if not ja_consultou("buscar_incidentes_semelhantes"):
            return "buscar_incidentes_semelhantes", {"consulta": relato[:1200]}
        return None

    try:
        # Reserva uma das oito chamadas ao modelo para a síntese sem ferramentas.
        for _ in range(MAX_RODADAS_N2 - 1):
            if monotonic() >= prazo:
                falhas.append("limite_tempo")
                break
            rodadas += 1
            try:
                resposta = _chat(
                    cliente, prazo, model=MODELO, messages=mensagens,
                    tools=executor.esquemas_disponiveis(), format=PlanoConsultas.model_json_schema(),
                    stream=False, think=False,
                    options={"temperature": 0, "num_predict": 500, "num_ctx": 4096},
                )
            except (TimeoutError, TimeoutException, ConnectionError, RequestError, ResponseError, ValueError) as erro:
                falhas.append(_codigo_falha(erro))
                break

            mensagem = resposta.message
            origem = "modelo"
            if not mensagem.tool_calls and mensagem.content and mensagem.content.lstrip().startswith("{"):
                try:
                    plano = PlanoConsultas.model_validate_json(mensagem.content)
                    if plano.chamadas:
                        # As duas formas de seleção passam pelo mesmo contrato de chamadas e pelo executor.
                        mensagem = Message(role="assistant", content="", tool_calls=[
                            {"function": {"name": c.nome, "arguments": c.argumentos.model_dump()}}
                            for c in plano.chamadas
                        ])
                        origem = "modelo_estruturado"
                except ValidationError:
                    falhas.append("plano_estruturado_invalido")
            if not mensagem.tool_calls:
                if getattr(resposta, "done_reason", None) == "length":
                    falhas.append("resposta_truncada")
                    mensagens.append({
                        "role": "user", "content": "Use as ferramentas nativas agora ou responda FINALIZAR. /no_think",
                    })
                    continue
                nomes = {chamada["ferramenta"] for chamada in chamadas}
                essenciais = {"consultar_status_servico", "consultar_logs", "consultar_metricas", "buscar_documentacao"}
                if not essenciais.issubset(nomes) and not lembrete_enviado and len(chamadas) < MAX_CHAMADAS_N2:
                    mensagens.append(mensagem)
                    mensagens.append({
                        "role": "user",
                        "content": "Antes de concluir, avalie quais observações ainda faltam para sustentar o diagnóstico e consulte a documentação técnica.",
                    })
                    lembrete_enviado = True
                    continue
                break

            mensagens.append(mensagem.model_copy(update={"content": ""}))
            limite = False
            for chamada in mensagem.tool_calls:
                if len(chamadas) >= MAX_CHAMADAS_N2 or monotonic() >= prazo:
                    falhas.append("limite_chamadas" if len(chamadas) >= MAX_CHAMADAS_N2 else "limite_tempo")
                    limite = True
                    break
                nome, argumentos = chamada.function.name, chamada.function.arguments
                resultado = executar_chamada(nome, argumentos, origem)
                mensagens.append({
                    "role": "tool", "tool_name": nome,
                    "content": json.dumps(resultado, ensure_ascii=False),
                })
            if limite or len(chamadas) >= MAX_CHAMADAS_N2:
                if not limite:
                    falhas.append("limite_chamadas")
                break
            # O controlador completa verificações exigidas pelas evidências coletadas.
            # O modelo seleciona o alvo e as consultas iniciais; as lacunas mudam com cada resultado.
            if alvos or observacoes:
                while len(chamadas) < MAX_CHAMADAS_N2 and monotonic() < prazo:
                    lacuna = proxima_lacuna()
                    if lacuna is None:
                        break
                    nome, argumentos = lacuna
                    executar_chamada(nome, argumentos, "cobertura_evidencias")
                if len(chamadas) >= MAX_CHAMADAS_N2:
                    falhas.append("limite_chamadas")
                if monotonic() >= prazo:
                    falhas.append("limite_tempo")
                break

        # A síntese recebe somente o relato e as observações realmente recuperadas.
        if monotonic() < prazo and rodadas < MAX_RODADAS_N2:
            rodadas += 1
            sintese = [
                {"role": "system", "content": (
                    "Proponha hipóteses e próximos passos no formato JSON fornecido. "
                    "Use códigos de hipóteses do catálogo e IDs de observações STS, LOG, MET, DEP, ALT, CHA ou HIS realmente presentes. "
                    "As referências da documentação ficam separadas. Não invente códigos ou identificadores. "
                    "O backend classificará as hipóteses. Retorne listas vazias se faltar fundamento.\n"
                    "Catálogo de causas: " + json.dumps({k: v.descricao for k, v in regras.items()}, ensure_ascii=False)
                )},
                {"role": "user", "content": json.dumps({
                    "relato": relato, "observacoes": list(observacoes.values()),
                    "documentacao": [
                        {"id": f["id"], "secao": f["secao"], "texto": f["texto"]} for f in fontes.values()
                    ],
                }, ensure_ascii=False)},
            ]
            try:
                resposta = _chat(
                    cliente, prazo, model=MODELO, messages=sintese, stream=False,
                    think=False, format=PropostaDiagnostico.model_json_schema(),
                    options={"temperature": 0, "num_predict": 900, "num_ctx": 4096},
                )
                proposta = PropostaDiagnostico.model_validate_json(resposta.message.content or "")
            except (TimeoutError, TimeoutException, ConnectionError, RequestError, ResponseError) as erro:
                falhas.append(_codigo_falha(erro))
            except (ValidationError, ValueError):
                falhas.append("diagnostico_estruturado_invalido")
        elif monotonic() >= prazo and "limite_tempo" not in falhas:
            falhas.append("limite_tempo")
    finally:
        if isinstance(provedor, EmbeddingOllama):
            provedor.prazo = prazo_anterior
        if real:
            infraestrutura.prazo = prazo_real_anterior

    validado = validar_diagnostico(relato, infraestrutura.instante, observacoes, fontes, proposta, real=real)
    if validado.referencias_invalidas:
        falhas.append("referencias_propostas_invalidas")
    return ResultadoInvestigacao(
        identificador, infraestrutura.id, validado.diagnostico, rodadas, chamadas,
        round((monotonic() - inicio) * 1000, 2), falhas,
    )
