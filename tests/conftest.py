import pytest

import database
from database import BancoDados


@pytest.fixture(autouse=True)
def isolar_banco_padrao(tmp_path, monkeypatch):
    """Cada teste recebe um arquivo temporário, inclusive nas APIs da versão 0.1."""
    monkeypatch.setattr(database, "BANCO_PADRAO", tmp_path / "resolveai.db")


@pytest.fixture
def banco():
    banco = BancoDados()
    banco.inicializar()
    return banco


class EmbeddingsFalsos:
    """Vetores conhecidos para testar a recuperação sem conectar ao Ollama."""

    def __init__(self):
        self.digest = "digest-teste"
        self.lotes = 0
        self.consultas = 0
        self.falhar_documentos = False
        self.falhar_consulta = False
        self.vetores = {
            "vpn": [1.0, 0.0, 0.0, 0.0, 0.0],
            "erp": [0.0, 1.0, 0.0, 0.0, 0.0],
            "internet": [0.0, 0.0, 1.0, 0.0, 0.0],
            "e-mail": [0.0, 0.0, 0.0, 1.0, 0.0],
        }
        self.vetores_consulta = {
            "acesso remoto instável": self.vetores["vpn"],
            "sistema de gestão": self.vetores["erp"],
            "navegação interrompida": self.vetores["internet"],
            "mensagem na caixa de saída": self.vetores["e-mail"],
            "impressora quebrada": [0.0, 0.0, 0.0, 0.0, 1.0],
        }

    def identidade(self):
        from embeddings import IdentidadeModelo
        return IdentidadeModelo("modelo-falso:teste", self.digest)

    def documentos(self, documentos):
        from embeddings import ErroEmbeddings
        self.lotes += 1
        if self.falhar_documentos:
            raise ErroEmbeddings("embeddings_indisponiveis", "Falha simulada.")
        return [
            next(vetor for servico, vetor in self.vetores.items() if servico in titulo.casefold())
            for titulo, _ in documentos
        ]

    def consulta(self, texto):
        from embeddings import ErroEmbeddings
        self.consultas += 1
        if self.falhar_consulta:
            raise ErroEmbeddings("embeddings_indisponiveis", "Falha simulada.")
        return self.vetores_consulta[texto]


@pytest.fixture
def provedor_falso():
    return EmbeddingsFalsos()


@pytest.fixture
def base_indexada(banco, provedor_falso):
    from rag import indexar_documentos
    indexar_documentos(banco, provedor_falso)
    return banco
