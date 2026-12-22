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
