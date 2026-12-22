"""Ferramentas de consulta e validação das chamadas feitas pelo modelo."""

from collections.abc import Mapping

from data import CHAMADOS, SERVICOS


def _normalizar_servico(servico: str) -> str:
    servico = servico.strip().casefold()
    if servico in {"e-mail", "e mail"}:
        return "email"
    return servico


def _servico_desconhecido(servico: str) -> dict:
    return {
        "ok": False,
        "erro": f"Serviço '{servico}' não cadastrado.",
        "servicos_disponiveis": list(SERVICOS),
    }


def consultar_status_servico(servico: str) -> dict:
    """Consulta a disponibilidade e os detalhes de um serviço corporativo.

    Args:
        servico: Nome do serviço. Valores disponíveis: vpn, email, erp, internet.
    """
    servico = _normalizar_servico(servico)
    if servico not in SERVICOS:
        return _servico_desconhecido(servico)

    return {"ok": True, "servico": servico, **SERVICOS[servico]}


def buscar_chamados_abertos(servico: str) -> dict:
    """Busca chamados abertos ou em atendimento relacionados a um serviço.

    Args:
        servico: Nome do serviço. Valores disponíveis: vpn, email, erp, internet.
    """
    servico = _normalizar_servico(servico)
    if servico not in SERVICOS:
        return _servico_desconhecido(servico)

    chamados = [
        chamado.copy()
        for chamado in CHAMADOS
        if chamado["servico"] == servico
        and chamado["status"] in {"aberto", "em_atendimento"}
    ]
    return {"ok": True, "servico": servico, "chamados": chamados}


# Somente funções presentes neste registro podem ser executadas pelo agente.
FERRAMENTAS = {
    "consultar_status_servico": consultar_status_servico,
    "buscar_chamados_abertos": buscar_chamados_abertos,
}


def executar_ferramenta(nome: str, argumentos: object) -> dict:
    """Valida os dados recebidos do modelo antes de executar a função."""
    if not isinstance(nome, str) or nome not in FERRAMENTAS:
        return {"ok": False, "erro": f"Ferramenta desconhecida: {nome}."}

    if not isinstance(argumentos, Mapping) or set(argumentos) != {"servico"}:
        return {
            "ok": False,
            "erro": "A ferramenta exige exatamente o argumento 'servico'.",
        }

    servico = argumentos["servico"]
    if not isinstance(servico, str) or not servico.strip():
        return {"ok": False, "erro": "O serviço deve ser um texto não vazio."}

    ferramenta = FERRAMENTAS[nome]
    return ferramenta(servico=servico)
