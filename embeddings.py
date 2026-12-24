"""Adaptador para gerar embeddings de busca usando o Ollama local."""

from contextlib import closing
from dataclasses import dataclass
from typing import Protocol
from time import monotonic

from httpx import RequestError
from ollama import Client, ResponseError

MODELO_EMBEDDING = "embeddinggemma:latest"


@dataclass(frozen=True)
class IdentidadeModelo:
    nome: str
    digest: str


class ErroEmbeddings(Exception):
    def __init__(self, codigo: str, mensagem: str):
        super().__init__(mensagem)
        self.codigo = codigo


class ProvedorEmbeddings(Protocol):
    def identidade(self) -> IdentidadeModelo: ...
    def documentos(self, documentos: list[tuple[str, str]]) -> list[list[float]]: ...
    def consulta(self, texto: str) -> list[float]: ...


class EmbeddingOllama:
    """Usa o mesmo modelo na indexação e nas consultas semânticas."""

    def __init__(self, modelo: str = MODELO_EMBEDDING, *, prazo: float | None = None):
        self.modelo = modelo if ":" in modelo else f"{modelo}:latest"
        self.prazo = prazo

    def _cliente(self) -> Client:
        restante = 120 if self.prazo is None else min(120, self.prazo - monotonic())
        if restante <= 0:
            raise ErroEmbeddings("limite_tempo", "Orçamento de tempo da investigação encerrado.")
        return Client(host="http://127.0.0.1:11434", timeout=restante)

    def identidade(self) -> IdentidadeModelo:
        try:
            with closing(self._cliente()) as cliente:
                modelos = cliente.list().models
        except (ConnectionError, RequestError, ResponseError) as erro:
            raise ErroEmbeddings(
                "embeddings_indisponiveis", "Não foi possível acessar o Ollama para gerar embeddings.",
            ) from erro
        except ValueError as erro:
            raise ErroEmbeddings("embeddings_invalidos", "Lista de modelos inválida.") from erro

        for modelo in modelos:
            if modelo.model == self.modelo and modelo.digest:
                return IdentidadeModelo(self.modelo, modelo.digest)
        raise ErroEmbeddings(
            "modelo_embeddings_ausente", f"Modelo {self.modelo} indisponível. Execute ollama pull {self.modelo}.",
        )

    def _gerar(self, textos: list[str]) -> list[list[float]]:
        try:
            with closing(self._cliente()) as cliente:
                resposta = cliente.embed(model=self.modelo, input=textos, truncate=False)
            return resposta.embeddings
        except ResponseError as erro:
            if erro.status_code == 404:
                raise ErroEmbeddings(
                    "modelo_embeddings_ausente", f"Modelo {self.modelo} não encontrado.",
                ) from erro
            raise ErroEmbeddings("embeddings_indisponiveis", "O Ollama falhou ao gerar embeddings.") from erro
        except (ConnectionError, RequestError) as erro:
            raise ErroEmbeddings("embeddings_indisponiveis", "O Ollama não respondeu à consulta de embeddings.") from erro
        except ValueError as erro:
            raise ErroEmbeddings("embeddings_invalidos", "Resposta de embeddings inválida.") from erro

    def documentos(self, documentos: list[tuple[str, str]]) -> list[list[float]]:
        return self._gerar([f"title: {titulo} | text: {texto}" for titulo, texto in documentos])

    def consulta(self, texto: str) -> list[float]:
        vetores = self._gerar([f"task: search result | query: {texto}"])
        if len(vetores) != 1:
            raise ErroEmbeddings("embeddings_invalidos", "O modelo não retornou o vetor da consulta.")
        return vetores[0]
