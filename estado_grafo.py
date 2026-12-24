"""Contrato serializável do grafo e dependências disponíveis durante a execução."""

from dataclasses import dataclass
from typing import Any, Callable, Literal, TypedDict

from ollama import Message

from tools import ExecutorFerramentas


class ChamadaPendente(TypedDict):
    nome: str
    argumentos: dict
    origem: str


class EstadoGrafo(TypedDict, total=False):
    thread_id: str
    solicitacao_id: str
    modo: Literal["n1", "n2", "auto"]
    rota: Literal["n1", "n2"]
    relato: str
    inicio: float
    prazo: float
    mensagens: list[dict]
    historico: list[dict]
    pendentes: list[ChamadaPendente]
    observacoes: dict[str, dict]
    fontes: dict[str, dict]
    alvos: list[str]
    resultados: list[tuple[str, dict]]
    buscas_sem_evidencia: list[str]
    chamadas: list[dict]
    falhas: list[str]
    rodadas: int
    chamadas_usadas: int
    lembrete: bool
    sintetizado: bool
    proposta: dict | None
    operacao: dict | None
    texto_sistema: bool
    texto: str | None
    instante_validacao: str
    diagnostico: dict | None
    resposta: str
    proximo: str


@dataclass
class ContextoGrafo:
    n1: ExecutorFerramentas | None
    n2: ExecutorFerramentas | None
    cliente: Any = None
    ao_executar_ferramenta: Callable | None = None

    def executor(self, rota: str) -> ExecutorFerramentas:
        executor = self.n2 if rota == "n2" else self.n1
        if executor is None:
            raise ValueError("A fonte de dados desta rota não está configurada.")
        return executor

    @property
    def principal(self) -> ExecutorFerramentas:
        return self.n1 or self.n2


def mensagem_serializavel(mensagem) -> dict:
    return mensagem.model_dump(exclude_none=True) if isinstance(mensagem, Message) else dict(mensagem)


def mensagens_ollama(mensagens: list[dict]) -> list:
    # Mantém a representação de mensagens do SDK para os consumidores da API existente.
    return [Message.model_validate(m) if m.get("role") == "assistant" else m for m in mensagens]
