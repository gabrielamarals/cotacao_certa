"""Avaliação separada dos incidentes inéditos da auditoria, com gabarito externo ao agente."""

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from autorizacao import ContextoUsuario
from avaliar import PASTA_AVALIACAO, avaliar_resultado, consolidar, salvar
from database import BancoDados
from embeddings import EmbeddingOllama
from investigacao import investigar
from rag import indexar_documentos
from simulador import InfraestruturaSimulada, _ler_json
from tools import ExecutorFerramentas


def cenarios():
    dados = json.loads((PASTA_AVALIACAO / "incidentes_auditoria.json").read_text(encoding="utf-8"))
    gabarito = json.loads((PASTA_AVALIACAO / "gabarito_auditoria.json").read_text(encoding="utf-8"))
    if set(gabarito) != {item["id"] for item in dados}:
        raise ValueError("Conjunto de incidentes incompatível com o gabarito.")
    instante = datetime.fromisoformat("2026-07-14T12:00:00+00:00")
    infra = _ler_json("infraestrutura.json")
    for item in dados:
        servico = item["servico"]
        def horario(minutos):
            return (instante - timedelta(minutes=minutos)).isoformat()

        cenario = {
            "id": item["id"], "relato": item["relato"], "instante": instante.isoformat(),
            "estados": {servico: item["estado"]}, "chamados": [], "alteracoes": [],
            "logs": [{"servico": servico, "codigo": codigo, "mensagem": codigo, "nivel": "ERRO",
                      "horario": horario(minutos), "fonte": "aplicacao"} for codigo, minutos in item["logs"]],
            "metricas": [{"servico": servico, "nome": nome, "valor": valor, "unidade": "contagem" if nome in
                         {"fila_smtp", "fila_processamento"} else "%", "horario": horario(minutos),
                         "fonte": f"monitor-{i}"} for i, (nome, valor, minutos) in enumerate(item["metricas"])],
        }
        causa = gabarito[item["id"]]
        esperado = {"id": item["id"], "categoria": "auditoria", "servicos_afetados": [servico],
                    "estado": "confirmada" if causa else "inconclusiva",
                    "causa": {"codigo": causa, "servico": servico} if causa else None}
        yield InfraestruturaSimulada(cenario, infra), esperado


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path, required=True, help="Prefixo dos relatórios JSON e CSV.")
    args = parser.parse_args()
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    casos = []
    with TemporaryDirectory() as pasta:
        banco = BancoDados(Path(pasta) / "auditoria.db")
        provedor = EmbeddingOllama()
        indexar_documentos(banco, provedor)
        for simulador, esperado in cenarios():
            executor = ExecutorFerramentas(banco, ContextoUsuario("auditoria", "consulta"),
                                           simulador=simulador, provedor_embeddings=provedor)
            resultado = investigar(simulador.relato, executor)
            caso = avaliar_resultado(resultado, esperado, simulador)
            casos.append(caso)
            salvar(args.saida, casos)
            print(esperado["id"], caso["acerto"], resultado.diagnostico["estado"], resultado.falhas, flush=True)
    print(json.dumps(consolidar(casos), ensure_ascii=False))
    return int(not all(caso["acerto"] for caso in casos))


if __name__ == "__main__":
    raise SystemExit(main())
