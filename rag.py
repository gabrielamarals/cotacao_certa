"""Indexação e recuperação semântica dos manuais técnicos do ResolveAI."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from data import SERVICOS
from database import BancoDados, agora_utc
from embeddings import ErroEmbeddings, IdentidadeModelo, ProvedorEmbeddings

PASTA_CONHECIMENTO = Path(__file__).with_name("conhecimento")
TAMANHO_CHUNK = 180
SOBREPOSICAO = 30
TOP_K = 3
SIMILARIDADE_MINIMA = 0.55
CONFIGURACAO_INDICE = f"palavras={TAMANHO_CHUNK};sobreposicao={SOBREPOSICAO};retrieval-v1"
TIPO_VETOR = np.dtype("<f4")


class ErroRAG(Exception):
    def __init__(self, codigo: str, mensagem: str):
        super().__init__(mensagem)
        self.codigo = codigo


@dataclass(frozen=True)
class Chunk:
    ordem: int
    secao: str
    texto: str


@dataclass(frozen=True)
class Documento:
    id: str
    servico: str
    titulo: str
    caminho: str
    versao: str
    chunks: tuple[Chunk, ...]


def dividir_documento(
    texto: str, tamanho: int = TAMANHO_CHUNK, sobreposicao: int = SOBREPOSICAO,
) -> tuple[str, tuple[Chunk, ...]]:
    """Divide por títulos Markdown e preserva a sobreposição dentro de uma seção."""
    if tamanho < 1 or not 0 <= sobreposicao < tamanho:
        raise ValueError("Tamanho ou sobreposição de chunks inválidos.")

    linhas = texto.strip().splitlines()
    if not linhas or not linhas[0].startswith("# ") or not linhas[0][2:].strip():
        raise ErroRAG("documento_invalido", "O documento deve começar com um título Markdown.")

    titulo = linhas[0][2:].strip()
    secao = titulo
    blocos = []
    conteudo = []
    for linha in linhas[1:]:
        cabecalho = re.fullmatch(r"#{2,6}\s+(.+)", linha.strip())
        if cabecalho:
            blocos.append((secao, "\n".join(conteudo).strip()))
            secao = cabecalho.group(1).strip()
            conteudo = []
        else:
            conteudo.append(linha)
    blocos.append((secao, "\n".join(conteudo).strip()))

    chunks = []
    for secao, bloco in blocos:
        palavras = list(re.finditer(r"\S+", bloco))
        for inicio in range(0, len(palavras), tamanho - sobreposicao):
            fim = min(inicio + tamanho, len(palavras))
            trecho = bloco[palavras[inicio].start():palavras[fim - 1].end()]
            chunks.append(Chunk(len(chunks) + 1, secao, trecho))
            if fim == len(palavras):
                break

    if not chunks:
        raise ErroRAG("documento_invalido", "O documento não possui conteúdo técnico.")
    return titulo, tuple(chunks)


def ler_documentos(pasta: Path = PASTA_CONHECIMENTO) -> list[Documento]:
    documentos = []
    for arquivo in sorted(pasta.glob("*.md")):
        nome = arquivo.stem
        servico = nome.split("-", 1)[0]
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", nome) or servico not in SERVICOS:
            raise ErroRAG("documento_invalido", f"Nome de documento inválido: {arquivo.name}.")
        try:
            dados = arquivo.read_bytes()
            titulo, chunks = dividir_documento(dados.decode("utf-8-sig"))
        except (OSError, UnicodeError) as erro:
            raise ErroRAG("documento_invalido", f"Não foi possível ler {arquivo.name}.") from erro
        documentos.append(Documento(
            id=f"KB-{nome.upper()}",
            servico=servico,
            titulo=titulo,
            caminho=f"{pasta.name}/{arquivo.name}",
            versao=hashlib.sha256(dados).hexdigest(),
            chunks=chunks,
        ))

    if not documentos:
        raise ErroRAG("base_vazia", "Nenhum documento Markdown encontrado. A indexação anterior foi preservada.")
    return documentos


def normalizar_vetor(vetor: object, dimensao: int | None = None) -> np.ndarray:
    """Valida o vetor e aplica a normalização L2 antes do armazenamento ou da comparação."""
    try:
        array = np.asarray(vetor, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as erro:
        raise ErroRAG("embedding_invalido", "Vetor de embedding inválido.") from erro
    if array.ndim != 1 or array.size == 0 or not np.all(np.isfinite(array)):
        raise ErroRAG("embedding_invalido", "O embedding precisa ser um vetor finito e não vazio.")
    if dimensao is not None and array.size != dimensao:
        raise ErroRAG("dimensoes_incompativeis", "As dimensões dos embeddings são incompatíveis.")
    norma = np.linalg.norm(array)
    if not np.isfinite(norma) or norma == 0:
        raise ErroRAG("embedding_invalido", "O embedding possui norma inválida.")
    return (array / norma).astype(TIPO_VETOR)


def similaridade_cosseno(matriz: np.ndarray, consulta: np.ndarray) -> np.ndarray:
    """Calcula o cosseno de uma consulta em relação a todos os vetores da matriz."""
    consulta = normalizar_vetor(consulta)
    if matriz.ndim != 2 or matriz.shape[1] != consulta.size:
        raise ErroRAG("dimensoes_incompativeis", "As dimensões dos embeddings são incompatíveis.")
    if matriz.shape[0] == 0:
        return np.empty(0, dtype=TIPO_VETOR)
    normalizados = np.vstack([normalizar_vetor(vetor, consulta.size) for vetor in matriz])
    return np.clip(normalizados @ consulta, -1.0, 1.0)


def _id_chunk(documento: Documento, chunk: Chunk) -> str:
    return f"{documento.id}#{chunk.ordem:03d}"


def _ler_indice(banco: BancoDados) -> list:
    with banco.transacao() as conexao:
        return conexao.execute(
            """
            SELECT c.*, d.titulo, d.servico, d.caminho, d.versao
            FROM chunks c JOIN documentos d ON d.id = c.documento_id
            ORDER BY c.id
            """
        ).fetchall()


def _vetores_salvos(linhas: list) -> np.ndarray:
    dimensao = linhas[0]["dimensao"]
    vetores = []
    for linha in linhas:
        if linha["dimensao"] != dimensao or len(linha["embedding"]) != dimensao * TIPO_VETOR.itemsize:
            raise ErroRAG("dimensoes_incompativeis", "O índice contém vetores incompatíveis.")
        vetor = np.frombuffer(linha["embedding"], dtype=TIPO_VETOR)
        vetores.append(normalizar_vetor(vetor, dimensao))
    return np.vstack(vetores)


def _indice_atualizado(
    linhas: list, documentos: list[Documento], identidade: IdentidadeModelo,
) -> bool:
    esperados = {
        _id_chunk(documento, chunk): (documento.versao, documento.caminho, chunk.secao, chunk.texto)
        for documento in documentos
        for chunk in documento.chunks
    }
    atuais = {
        linha["id"]: (linha["versao"], linha["caminho"], linha["secao"], linha["texto"])
        for linha in linhas
    }
    if atuais != esperados or any(
        linha["modelo"] != identidade.nome or linha["digest_modelo"] != identidade.digest
        or linha["configuracao"] != CONFIGURACAO_INDICE
        for linha in linhas
    ):
        return False
    try:
        _vetores_salvos(linhas)
    except ErroRAG:
        return False
    return True


def indexar_documentos(
    banco: BancoDados, provedor: ProvedorEmbeddings, pasta: Path = PASTA_CONHECIMENTO,
) -> dict:
    """Gera o novo índice por completo antes de substituí-lo em uma transação."""
    banco.inicializar()
    documentos = ler_documentos(pasta)
    identidade = provedor.identidade()
    linhas = _ler_indice(banco)
    partes = [(documento, chunk) for documento in documentos for chunk in documento.chunks]

    if _indice_atualizado(linhas, documentos, identidade):
        return {
            "documentos": len(documentos), "chunks": len(partes),
            "dimensao": linhas[0]["dimensao"], "reutilizado": True,
        }

    vetores = []
    dimensao = None
    for inicio in range(0, len(partes), 16):
        lote = partes[inicio:inicio + 16]
        textos = [(f"{doc.titulo} — {chunk.secao}", chunk.texto) for doc, chunk in lote]
        embeddings = provedor.documentos(textos)
        if len(embeddings) != len(lote):
            raise ErroRAG("embedding_invalido", "O modelo não retornou todos os embeddings do lote.")
        for embedding in embeddings:
            vetor = normalizar_vetor(embedding, dimensao)
            dimensao = vetor.size
            vetores.append(vetor)

    if provedor.identidade() != identidade:
        raise ErroRAG("modelo_alterado", "O modelo de embeddings mudou durante a indexação. Tente novamente.")
    if ler_documentos(pasta) != documentos:
        raise ErroRAG("documentos_alterados", "Os documentos mudaram durante a indexação. Tente novamente.")

    momento = agora_utc()
    with banco.transacao(escrita=True) as conexao:
        # A exclusão em cascata afeta somente os chunks da base documental.
        conexao.execute("DELETE FROM documentos")
        conexao.executemany(
            "INSERT INTO documentos (id, servico, titulo, caminho, versao, indexado_em) VALUES (?, ?, ?, ?, ?, ?)",
            [(doc.id, doc.servico, doc.titulo, doc.caminho, doc.versao, momento) for doc in documentos],
        )
        conexao.executemany(
            """
            INSERT INTO chunks (
                id, documento_id, ordem, secao, texto, embedding, dimensao,
                modelo, digest_modelo, configuracao
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (_id_chunk(doc, chunk), doc.id, chunk.ordem, chunk.secao, chunk.texto,
                 vetor.tobytes(), vetor.size, identidade.nome, identidade.digest, CONFIGURACAO_INDICE)
                for (doc, chunk), vetor in zip(partes, vetores, strict=True)
            ],
        )
    return {"documentos": len(documentos), "chunks": len(partes), "dimensao": dimensao, "reutilizado": False}


def buscar_documentacao(
    banco: BancoDados, provedor: ProvedorEmbeddings, consulta: str,
    *, top_k: int = TOP_K, similaridade_minima: float = SIMILARIDADE_MINIMA,
) -> dict:
    """Recupera até top_k trechos com pontuação acima do limite de relevância."""
    if not isinstance(consulta, str) or not consulta.strip() or len(consulta) > 1200:
        return {"ok": False, "codigo": "consulta_invalida", "erro": "Informe uma consulta de até 1200 caracteres.", "resultados": []}
    if top_k < 1 or not -1 <= similaridade_minima <= 1:
        raise ValueError("Parâmetros de recuperação inválidos.")

    try:
        linhas = _ler_indice(banco)
        if not linhas:
            raise ErroRAG("indice_vazio", "A base técnica ainda não foi indexada. Execute indexar_documentos.py.")

        identidade = provedor.identidade()
        if any(
            linha["modelo"] != identidade.nome or linha["digest_modelo"] != identidade.digest
            or linha["configuracao"] != CONFIGURACAO_INDICE
            for linha in linhas
        ):
            raise ErroRAG("indice_desatualizado", "O modelo ou a configuração de embeddings mudou. Reindexe os documentos.")
        matriz = _vetores_salvos(linhas)

        vetor_consulta = normalizar_vetor(provedor.consulta(consulta.strip()), matriz.shape[1])
        if provedor.identidade() != identidade:
            raise ErroRAG("modelo_alterado", "O modelo mudou durante a consulta. Reindexe se necessário.")
        pontuacoes = similaridade_cosseno(matriz, vetor_consulta)

        indices = np.argsort(-pontuacoes, kind="stable")
        resultados = []
        for indice in indices:
            if pontuacoes[indice] < similaridade_minima or len(resultados) == top_k:
                break
            linha = linhas[indice]
            resultados.append({
                "id": linha["id"], "documento": linha["documento_id"], "titulo": linha["titulo"],
                "servico": linha["servico"], "caminho": linha["caminho"], "secao": linha["secao"],
                "texto": linha["texto"], "versao": linha["versao"],
                "similaridade": round(float(pontuacoes[indice]), 4),
            })
        if not resultados:
            return {
                "ok": True, "codigo": "sem_evidencias", "resultados": [],
                "mensagem": "Nenhum trecho relevante foi encontrado. Não há evidências técnicas suficientes.",
            }
        return {"ok": True, "codigo": "documentos_recuperados", "resultados": resultados}

    except (ErroRAG, ErroEmbeddings) as erro:
        return {"ok": False, "codigo": erro.codigo, "erro": str(erro), "resultados": []}
