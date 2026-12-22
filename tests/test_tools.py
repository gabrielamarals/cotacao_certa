import pytest

from tools import (
    buscar_chamados_abertos,
    consultar_status_servico,
    executar_ferramenta,
)


@pytest.mark.parametrize(
    ("servico", "status"),
    [
        ("vpn", "instavel"),
        ("email", "operacional"),
        ("erp", "operacional"),
        ("internet", "indisponivel"),
    ],
)
def test_consulta_status_dos_servicos(servico, status):
    resultado = consultar_status_servico(servico)

    assert resultado["ok"]
    assert resultado["servico"] == servico
    assert resultado["status"] == status


def test_busca_somente_chamados_abertos_do_servico():
    resultado = buscar_chamados_abertos("vpn")

    assert resultado["ok"]
    chamados = resultado["chamados"]
    assert {chamado["id"] for chamado in chamados} == {
        "CH-1001", "CH-1002", "CH-1003"
    }
    assert all(chamado["servico"] == "vpn" for chamado in chamados)
    assert all(chamado["status"] in {"aberto", "em_atendimento"} for chamado in chamados)


def test_busca_sem_chamados_eh_uma_consulta_valida():
    assert buscar_chamados_abertos("erp") == {
        "ok": True,
        "servico": "erp",
        "chamados": [],
    }


@pytest.mark.parametrize("ferramenta", [
    consultar_status_servico,
    buscar_chamados_abertos,
])
def test_servico_desconhecido(ferramenta):
    resultado = ferramenta("impressora")

    assert not resultado["ok"]
    assert "impressora" in resultado["erro"]
    assert "vpn" in resultado["servicos_disponiveis"]


@pytest.mark.parametrize("servico", [" EMAIL ", "E-mail", "e mail"])
def test_normaliza_nome_do_servico(servico):
    resultado = executar_ferramenta("consultar_status_servico", {"servico": servico})

    assert resultado["ok"]
    assert resultado["servico"] == "email"


def test_ferramenta_nao_autorizada():
    resultado = executar_ferramenta("apagar_chamado", {"servico": "vpn"})

    assert not resultado["ok"]
    assert "desconhecida" in resultado["erro"]


@pytest.mark.parametrize("argumentos", [
    {},
    {"servico": "vpn", "extra": True},
    {"nome": "vpn"},
    {"servico": 123},
    {"servico": None},
    {"servico": ["vpn"]},
    {"servico": "  "},
    ["vpn"],
    None,
])
def test_argumentos_invalidos(argumentos):
    resultado = executar_ferramenta("consultar_status_servico", argumentos)

    assert not resultado["ok"]
    assert "erro" in resultado
