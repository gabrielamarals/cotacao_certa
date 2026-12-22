import json
import shutil
import sqlite3

import numpy as np
import pytest

from autorizacao import ContextoUsuario
from database import BancoDados
from embeddings import ErroEmbeddings
from rag import (
    PASTA_CONHECIMENTO, ErroRAG, buscar_documentacao, dividir_documento,
    indexar_documentos, normalizar_vetor, similaridade_cosseno,
)
from tools import ExecutorFerramentas


def test_chunks_respeitam_secoes_e_sobreposicao():
    texto = "# Manual\n\n## Primeira\n" + " ".join(f"p{i}" for i in range(10))
    texto += "\n\n## Segunda\nultimo trecho"

    titulo, chunks = dividir_documento(texto, tamanho=5, sobreposicao=2)

    assert titulo == "Manual"
    assert [chunk.secao for chunk in chunks] == ["Primeira", "Primeira", "Primeira", "Segunda"]
    assert [chunk.ordem for chunk in chunks] == [1, 2, 3, 4]
    assert chunks[0].texto == "p0 p1 p2 p3 p4"
    assert chunks[1].texto == "p3 p4 p5 p6 p7"
    assert chunks[2].texto == "p6 p7 p8 p9"
    assert chunks[3].texto == "ultimo trecho"


@pytest.mark.parametrize("texto", ["", "Sem título", "# Manual\n## Seção\n"])
def test_chunk_rejeita_documento_sem_conteudo_valido(texto):
    with pytest.raises(ErroRAG):
        dividir_documento(texto)


def test_chunk_rejeita_sobreposicao_invalida():
    with pytest.raises(ValueError):
        dividir_documento("# Manual\nTexto", tamanho=3, sobreposicao=3)


def test_similaridade_do_cosseno_normaliza_vetores():
    matriz = np.array([[3, 4], [0, 2], [-3, -4]], dtype=float)
    consulta = np.array([6, 8], dtype=float)

    assert np.allclose(similaridade_cosseno(matriz, consulta), [1.0, 0.8, -1.0])
    normalizado = normalizar_vetor([3, 4])
    assert normalizado.dtype == np.dtype("<f4")
    assert np.isclose(np.linalg.norm(normalizado), 1)


@pytest.mark.parametrize("vetor", [[], [0, 0], [float("nan"), 1], [float("inf")], [[1, 0]], ["a"]])
def test_vetores_invalidos_sao_rejeitados(vetor):
    with pytest.raises(ErroRAG):
        normalizar_vetor(vetor)


def test_cosseno_rejeita_dimensoes_incompativeis():
    with pytest.raises(ErroRAG):
        similaridade_cosseno(np.array([[1, 0]]), np.array([1, 0, 0]))


@pytest.mark.parametrize(("consulta", "servico"), [
    ("acesso remoto instável", "vpn"),
    ("sistema de gestão", "erp"),
    ("navegação interrompida", "internet"),
    ("mensagem na caixa de saída", "email"),
])
def test_recuperacao_semantica_retorna_o_servico_e_referencias(base_indexada, provedor_falso, consulta, servico):
    resultado = buscar_documentacao(base_indexada, provedor_falso, consulta)

    assert resultado["ok"]
    assert resultado["codigo"] == "documentos_recuperados"
    assert len(resultado["resultados"]) == 3
    assert {trecho["servico"] for trecho in resultado["resultados"]} == {servico}
    assert all(trecho["similaridade"] == 1 for trecho in resultado["resultados"])
    assert all(trecho["id"].startswith("KB-") and trecho["texto"] for trecho in resultado["resultados"])
    assert all(trecho["caminho"] == f"conhecimento/{servico}.md" for trecho in resultado["resultados"])


def test_nenhum_resultado_relevante(base_indexada, provedor_falso):
    resultado = buscar_documentacao(base_indexada, provedor_falso, "impressora quebrada")

    assert resultado["ok"]
    assert resultado["codigo"] == "sem_evidencias"
    assert resultado["resultados"] == []
    assert "evidências" in resultado["mensagem"]


def test_top_k_e_limite_sao_aplicados(base_indexada, provedor_falso):
    provedor_falso.vetores_consulta["consulta mista"] = [3, 4, 0, 0, 0]

    resultado = buscar_documentacao(
        base_indexada, provedor_falso, "consulta mista", top_k=5, similaridade_minima=0.55,
    )
    assert [item["servico"] for item in resultado["resultados"]] == ["erp"] * 3 + ["vpn"] * 2
    assert [item["similaridade"] for item in resultado["resultados"]] == [0.8] * 3 + [0.6] * 2

    somente_erp = buscar_documentacao(
        base_indexada, provedor_falso, "consulta mista", top_k=5, similaridade_minima=0.7,
    )
    assert len(somente_erp["resultados"]) == 3


def test_indice_vazio_dispensa_inferencia(banco, provedor_falso):
    resultado = buscar_documentacao(banco, provedor_falso, "acesso remoto instável")
    assert resultado["codigo"] == "indice_vazio"
    assert provedor_falso.consultas == 0


def test_indexacao_persistente_reutiliza_os_embeddings(base_indexada, provedor_falso):
    lotes = provedor_falso.lotes
    reaberto = BancoDados(base_indexada.caminho)

    resultado = indexar_documentos(reaberto, provedor_falso)

    assert resultado == {"documentos": 4, "chunks": 12, "dimensao": 5, "reutilizado": True}
    assert provedor_falso.lotes == lotes
    with reaberto.transacao() as conexao:
        linha = conexao.execute("SELECT embedding, dimensao FROM chunks LIMIT 1").fetchone()
        assert isinstance(linha["embedding"], bytes)
        assert len(linha["embedding"]) == 4 * linha["dimensao"]


def test_indexacao_reage_a_documento_modificado(banco, provedor_falso, tmp_path):
    pasta = tmp_path / "conhecimento"
    shutil.copytree(PASTA_CONHECIMENTO, pasta)
    indexar_documentos(banco, provedor_falso, pasta)
    lotes = provedor_falso.lotes
    with (pasta / "vpn.md").open("a", encoding="utf-8") as arquivo:
        arquivo.write("\n\n## Registro adicional\nDetalhes de um novo procedimento técnico.\n")

    resultado = indexar_documentos(banco, provedor_falso, pasta)

    assert resultado["reutilizado"] is False
    assert resultado["chunks"] == 13
    assert provedor_falso.lotes > lotes


def test_falha_de_reindexacao_preserva_indice_anterior(banco, provedor_falso, tmp_path):
    pasta = tmp_path / "conhecimento"
    shutil.copytree(PASTA_CONHECIMENTO, pasta)
    indexar_documentos(banco, provedor_falso, pasta)
    antes = buscar_documentacao(banco, provedor_falso, "acesso remoto instável")
    with (pasta / "vpn.md").open("a", encoding="utf-8") as arquivo:
        arquivo.write("\n\n## Registro adicional\nNovo detalhe.\n")
    provedor_falso.falhar_documentos = True

    with pytest.raises(ErroEmbeddings):
        indexar_documentos(banco, provedor_falso, pasta)

    depois = buscar_documentacao(banco, provedor_falso, "acesso remoto instável")
    assert depois == antes


def test_modelo_alterado_exige_reindexacao(base_indexada, provedor_falso):
    provedor_falso.digest = "novo-digest"
    assert buscar_documentacao(base_indexada, provedor_falso, "acesso remoto instável")["codigo"] == "indice_desatualizado"

    resultado = indexar_documentos(base_indexada, provedor_falso)
    assert not resultado["reutilizado"]
    assert buscar_documentacao(base_indexada, provedor_falso, "acesso remoto instável")["ok"]


def test_dimensao_da_consulta_eh_validada(base_indexada, provedor_falso):
    provedor_falso.vetores_consulta["invalida"] = [1, 0]
    resultado = buscar_documentacao(base_indexada, provedor_falso, "invalida")
    assert resultado["codigo"] == "dimensoes_incompativeis"
    assert resultado["resultados"] == []


def test_erro_do_provedor_eh_tratado(base_indexada, provedor_falso):
    provedor_falso.falhar_consulta = True
    resultado = buscar_documentacao(base_indexada, provedor_falso, "acesso remoto instável")
    assert resultado["codigo"] == "embeddings_indisponiveis"
    assert resultado["resultados"] == []


def test_migracao_v1_preserva_chamado_e_auditoria(tmp_path):
    banco = BancoDados(tmp_path / "antigo.db")
    with banco.transacao(escrita=True) as conexao:
        BancoDados._criar_schema_inicial(conexao)
        conexao.execute("PRAGMA user_version = 1")
        conexao.execute(
            """
            INSERT INTO chamados (servico, status, prioridade, resumo, resumo_normalizado, tipo, escopo)
            VALUES ('erp', 'aberto', 'media', 'Chamado original', 'chamado original', 'falha_acesso', 'individual')
            """
        )
        conexao.execute(
            """
            INSERT INTO auditoria
            (momento, solicitacao_id, execucao_id, usuario, perfil, ferramenta, evento, argumentos)
            VALUES ('data', 's', 'e', 'usuario', 'consulta', 'consultar_chamado', 'sucesso', '{}')
            """
        )
        conexao.execute(
            """
            INSERT INTO observacoes (chamado_id, texto, autor, criado_em, solicitacao_id)
            VALUES (1007, 'Observação original', 'usuario', 'data', 's')
            """
        )

    banco.inicializar()
    banco.inicializar()
    with banco.transacao() as conexao:
        assert conexao.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conexao.execute("SELECT resumo FROM chamados WHERE id=1007").fetchone()[0] == "Chamado original"
        assert conexao.execute("SELECT texto FROM observacoes").fetchone()[0] == "Observação original"
        assert conexao.execute("SELECT usuario, referencias FROM auditoria").fetchone()[:] == ("usuario", None)
        assert conexao.execute("SELECT COUNT(*) FROM documentos").fetchone()[0] == 0
        assert conexao.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("perfil", ["consulta", "operador_n1"])
def test_ferramenta_rag_permitida_auditada_sem_confirmacao(base_indexada, provedor_falso, perfil):
    def confirmar(proposta):
        pytest.fail("Uma busca documental não pode solicitar confirmação.")

    executor = ExecutorFerramentas(
        base_indexada, ContextoUsuario("usuario", perfil), confirmar,
        provedor_embeddings=provedor_falso,
    )
    resultado = executor.executar("buscar_documentacao", {"consulta": "acesso remoto instável"})

    assert resultado["ok"]
    assert "buscar_documentacao" in {f["function"]["name"] for f in executor.esquemas_disponiveis()}
    with base_indexada.transacao() as conexao:
        registro = conexao.execute("SELECT * FROM auditoria ORDER BY id DESC LIMIT 1").fetchone()
        assert registro["evento"] == "sucesso"
        assert registro["perfil"] == perfil
        assert json.loads(registro["referencias"]) == [item["id"] for item in resultado["resultados"]]
        assert "acesso remoto instável" not in registro["argumentos"]
        assert "sha256" in json.loads(registro["argumentos"])["consulta"]


@pytest.mark.parametrize("argumentos", [{}, {"consulta": ""}, {"consulta": 123}, {"consulta": "VPN", "confirmado": True}])
def test_argumentos_invalidos_da_busca_sao_recusados(base_indexada, provedor_falso, argumentos):
    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)
    resultado = executor.executar("buscar_documentacao", argumentos)

    assert resultado["codigo"] == "argumentos_invalidos"
    assert provedor_falso.consultas == 0


def test_perfil_sem_leitura_nao_pode_buscar_documentacao(base_indexada, provedor_falso):
    executor = ExecutorFerramentas(
        base_indexada, ContextoUsuario("anonimo", "outro"), provedor_embeddings=provedor_falso,
    )
    assert executor.executar("buscar_documentacao", {"consulta": "acesso remoto instável"})["codigo"] == "sem_permissao"
    assert provedor_falso.consultas == 0


def test_busca_sem_resultados_eh_auditada(base_indexada, provedor_falso):
    executor = ExecutorFerramentas(base_indexada, provedor_embeddings=provedor_falso)
    resultado = executor.executar("buscar_documentacao", {"consulta": "impressora quebrada"})
    assert resultado["codigo"] == "sem_evidencias"
    with base_indexada.transacao() as conexao:
        registro = conexao.execute("SELECT * FROM auditoria ORDER BY id DESC LIMIT 1").fetchone()
        assert registro["codigo_resultado"] == "sem_evidencias"
        assert json.loads(registro["referencias"]) == []
