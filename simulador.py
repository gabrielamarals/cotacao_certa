"""Laboratório determinístico e somente de leitura da infraestrutura Horizonte."""

import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from incidentes import ErroIncidente
from normalizacao import normalizar_texto

PASTA_SIMULACAO = Path(__file__).with_name("simulacao")


def _ler_json(nome: str):
    with (PASTA_SIMULACAO / nome).open(encoding="utf-8-sig") as arquivo:
        return json.load(arquivo)


def catalogo_cenarios() -> list[dict]:
    return [{"id": cenario["id"], "relato": cenario["relato"]} for cenario in _ler_json("cenarios.json")]


class InfraestruturaSimulada:
    """Expõe observações de um único cenário, sem acesso à infraestrutura real."""

    def __init__(self, cenario: dict, infraestrutura: dict):
        self._cenario = deepcopy(cenario)
        self._infra = deepcopy(infraestrutura)
        self.id = cenario["id"]
        self.relato = cenario["relato"]
        self.instante = cenario["instante"]
        datetime.fromisoformat(self.instante)
        self.servicos = tuple(self._infra["servicos"])
        if not set(cenario["estados"]).issubset(self.servicos):
            raise ValueError("O cenário contém serviços desconhecidos.")
        self._registros = {}
        for classe, prefixo in (
            ("logs", "LOG"), ("metricas", "MET"), ("alteracoes", "ALT"), ("chamados", "CHA")
        ):
            self._registros[classe] = [
                {
                    **registro,
                    "tipo": {"logs": "log", "metricas": "metrica", "alteracoes": "alteracao", "chamados": "chamado"}[classe],
                    "id": f"{prefixo}-{indice:03d}",
                    **({"id_chamado": registro["id"]} if classe == "chamados" else {}),
                }
                for indice, registro in enumerate(cenario[classe], 1)
            ]

    @classmethod
    def carregar(cls, id_cenario: str):
        for cenario in _ler_json("cenarios.json"):
            if cenario["id"] == id_cenario.upper():
                return cls(cenario, _ler_json("infraestrutura.json"))
        raise ValueError(f"Cenário desconhecido: {id_cenario}. Use --listar-cenarios.")

    def _servico(self, servico: str) -> str:
        nome = normalizar_texto(servico)
        ambiguos = self._infra["aliases_ambiguos"]
        if nome in ambiguos:
            raise ErroIncidente("servico_ambiguo", "Informe um serviço específico.", candidatos=ambiguos[nome])
        for codigo, dados in self._infra["servicos"].items():
            nomes = [codigo, dados["nome"], *dados["aliases"]]
            if nome in {normalizar_texto(item) for item in nomes}:
                return codigo
        raise ErroIncidente(
            "servico_desconhecido", f"Serviço '{servico}' não existe no laboratório.",
            servicos_disponiveis=list(self.servicos),
        )

    def _status(self, servico: str) -> dict:
        return {
            "id": f"STS-{servico.upper().replace('_', '-')}",
            "tipo": "status",
            "servico": servico,
            "status": self._cenario["estados"].get(servico, "operacional"),
            "horario": self.instante,
            "fonte": "monitoramento-simulado",
        }

    def consultar_status_servico(self, servico: str) -> dict:
        if normalizar_texto(servico) == "todos":
            evidencias = [self._status(codigo) for codigo in self.servicos]
            return {"ok": True, "evidencias": evidencias}
        codigo = self._servico(servico)
        evidencia = self._status(codigo)
        return {"ok": True, "servico": codigo, "status": evidencia["status"], "evidencias": [evidencia]}

    def consultar_dependencias(self, servico: str) -> dict:
        codigo = self._servico(servico)
        dependencias = self._infra["servicos"][codigo]["depende_de"]
        evidencias = [self._status(codigo)]
        for dependencia in dependencias:
            evidencias.append({
                "id": f"DEP-{codigo.upper()}-{dependencia.upper()}".replace("_", "-"),
                "tipo": "dependencia",
                "servico": codigo,
                "depende_de": dependencia,
                "horario": self.instante,
                "fonte": "inventario-simulado",
            })
            evidencias.append(self._status(dependencia))
        return {"ok": True, "servico": codigo, "dependencias": list(dependencias), "evidencias": evidencias}

    def _consultar_registros(self, classe: str, servico: str) -> dict:
        codigo = self._servico(servico)
        evidencias = [registro for registro in self._registros[classe] if registro["servico"] == codigo]
        return {"ok": True, "servico": codigo, "evidencias": deepcopy(evidencias),
                "mensagem": "Sem registros disponíveis nesta amostra." if not evidencias else "Registros simulados coletados."}

    def consultar_logs(self, servico: str) -> dict:
        return self._consultar_registros("logs", servico)

    def consultar_metricas(self, servico: str) -> dict:
        return self._consultar_registros("metricas", servico)

    def consultar_alteracoes_recentes(self, servico: str) -> dict:
        return self._consultar_registros("alteracoes", servico)

    def buscar_chamados_abertos(self, servico: str) -> dict:
        return self._consultar_registros("chamados", servico)

    def consultar_chamado(self, id_chamado: str) -> dict:
        for registro in self._registros["chamados"]:
            if registro["id_chamado"].upper() == id_chamado.upper():
                return {"ok": True, "evidencias": [deepcopy(registro)]}
        raise ErroIncidente("chamado_inexistente", "Chamado inexistente neste cenário simulado.")

    def buscar_incidentes_semelhantes(self, consulta: str) -> dict:
        palavras = set(normalizar_texto(consulta).split())
        palavras -= {"a", "o", "de", "do", "da", "em", "e", "com", "no", "na", "um", "uma"}
        candidatos = []
        for incidente in self._infra["historico"]:
            texto = normalizar_texto(f"{incidente['servico']} {incidente['sintomas']}")
            similaridade = len(palavras & set(texto.split()))
            if similaridade:
                candidatos.append((similaridade, incidente))
        candidatos.sort(key=lambda item: (-item[0], item[1]["id"]))
        evidencias = [{"tipo": "historico", **deepcopy(incidente)} for _, incidente in candidatos[:3]]
        return {"ok": True, "evidencias": evidencias, "mensagem": "Histórico é contexto, não comprova a causa atual."}
