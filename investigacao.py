"""Contratos, prompts, limites e interface de avaliação da investigação N2."""

from contextlib import closing
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from httpx import RequestError, TimeoutException
from ollama import Client, ResponseError
from pydantic import BaseModel, ConfigDict, Field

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
    proposta: dict | None = None
    instante_validacao: str | None = None
    alvos: list[str] | None = None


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
    """API pública de avaliação N2 executada no mesmo grafo da interface."""
    from estado_grafo import ContextoGrafo
    from sessoes import SessaoGrafo

    if executor.infraestrutura is None:
        raise ValueError("A investigação N2 exige uma fonte de infraestrutura.")
    if not relato.strip() or tempo_maximo <= 0:
        raise ValueError("Informe um relato e um orçamento de tempo positivo.")
    inicio = monotonic()
    contexto = ContextoGrafo(None, executor, cliente, ao_executar_ferramenta)
    with SessaoGrafo(contexto, "n2") as sessao:
        resultado = sessao.nova_solicitacao(relato, tempo_maximo=tempo_maximo)
    return ResultadoInvestigacao(
        resultado["solicitacao_id"], executor.infraestrutura.id, resultado["diagnostico"],
        resultado["rodadas"], resultado["chamadas"], round((monotonic() - inicio) * 1000, 2),
        resultado["falhas"], resultado["proposta"], resultado["instante_validacao"], resultado["alvos"],
    )
