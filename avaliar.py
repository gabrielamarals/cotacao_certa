"""Executa a avaliação N2 com o Ollama real em um banco temporário isolado."""

import argparse
import csv
import json
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np

from atribuicao import medir_contribuicao, coleta_deterministica
from autorizacao import ContextoUsuario
from database import BancoDados
from embeddings import EmbeddingOllama
from investigacao import investigar, ResultadoInvestigacao, MODELO
from rag import indexar_documentos
from simulador import InfraestruturaSimulada
from tools import ExecutorFerramentas

PASTA_AVALIACAO = Path(__file__).with_name("avaliacao")


def avaliar_resultado(resultado: ResultadoInvestigacao, esperado: dict, simulador=None) -> dict:
    diagnostico = resultado.diagnostico
    causa = diagnostico["causa_raiz"]
    obtida = {"codigo": causa["codigo"], "servico": causa["servico"]} if causa else None
    observadas = {e["id"]: e for e in diagnostico["evidencias"]}
    ids_citados = causa["evidencias"] if causa else []
    tipos_citados = {observadas[id_e]["tipo"] for id_e in ids_citados if id_e in observadas}
    fundamentada = (
        not causa or (
            all(citado in observadas for citado in ids_citados)
            and {"log", "metrica", "status"}.issubset(tipos_citados)
        )
    )
    criterios = {
        "estado": diagnostico["estado"] == esperado["estado"],
        "causa": obtida == esperado["causa"],
        "impacto": set(diagnostico["servicos_afetados"]) == set(esperado["servicos_afetados"]),
        "evidencias": fundamentada,
        "rag_consultado": any(chamada["ferramenta"] == "buscar_documentacao" and chamada["ok"] for chamada in resultado.chamadas),
        "limites": resultado.rodadas <= 8 and len(resultado.chamadas) <= 16,
    }
    atribuicao = medir_contribuicao(resultado, esperado)
    if atribuicao:
        atribuicao["coleta_deterministica"] = coleta_deterministica(resultado, simulador)
    return {
        "atribuicao": atribuicao,
        "id": esperado["id"], "categoria": esperado["categoria"],
        "acerto": all(criterios.values()),
        "falsa_confirmacao": causa is not None and (obtida != esperado["causa"] or not fundamentada),
        "criterios": criterios, "esperado": esperado,
        "resultado": asdict(resultado),
    }


def consolidar(casos: list[dict]) -> dict:
    if not casos:
        return {"total": 0}
    latencias = [caso["resultado"]["latencia_ms"] for caso in casos]
    chamadas = [len(caso["resultado"]["chamadas"]) for caso in casos]
    falhas = Counter(falha for caso in casos for falha in caso["resultado"]["falhas"])
    erros_criterios = Counter(
        chave for caso in casos for chave, passou in caso["criterios"].items() if not passou
    )
    atribuicoes = [caso["atribuicao"] for caso in casos if caso.get("atribuicao")]
    comparaveis = [a["coleta_deterministica"] for a in atribuicoes if a["coleta_deterministica"]["estado"] == "completa"]
    return {
        "atribuicao": {
            "casos": len(atribuicoes), "causa_mudou_sem_sintese": sum(a["causa_mudou"] for a in atribuicoes),
            "causa_proposta_pelo_modelo": sum(a["modelo_acertou_causa"] is True for a in atribuicoes),
            "casos_com_causa_esperada": sum(a["modelo_acertou_causa"] is not None for a in atribuicoes),
            "com_passos_adicionados": sum(bool(a["passos_adicionados"]) for a in atribuicoes),
            "com_hipoteses_adicionadas": sum(bool(a["hipoteses_adicionadas"]) for a in atribuicoes),
            "chamadas_modelo": sum(a["chamadas_modelo"] for a in atribuicoes),
            "chamadas_controlador": sum(a["chamadas_controlador"] for a in atribuicoes),
            "coleta_comparavel": len(comparaveis),
            "mesma_causa_e_impacto": sum(a["mesma_causa"] and a["mesmo_impacto"] for a in comparaveis),
            "propostas_por_situacao": dict(Counter(h["avaliacao"] for a in atribuicoes for h in a["propostas"])),
        },
        "total": len(casos),
        "acertos": sum(caso["acerto"] for caso in casos),
        "taxa_acerto_pct": round(100 * sum(caso["acerto"] for caso in casos) / len(casos), 2),
        "falsas_confirmacoes": sum(caso["falsa_confirmacao"] for caso in casos),
        "latencia_media_ms": round(float(np.mean(latencias)), 2),
        "latencia_p50_ms": round(float(np.percentile(latencias, 50)), 2),
        "latencia_p95_ms": round(float(np.percentile(latencias, 95)), 2),
        "chamadas_total": sum(chamadas),
        "chamadas_media": round(float(np.mean(chamadas)), 2),
        "chamadas_max": max(chamadas),
        "falhas": dict(falhas),
        "criterios_nao_atendidos": dict(erros_criterios),
    }


def salvar(destino: Path, casos: list[dict], modelo: str = MODELO) -> None:
    relatorio = {"modelo": modelo, "resumo": consolidar(casos), "casos": casos}
    json_path = destino.with_suffix(".json")
    temporario = json_path.with_suffix(".json.tmp")
    temporario.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    temporario.replace(json_path)
    with destino.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=[
            "id", "categoria", "acerto", "falsa_confirmacao", "estado", "causa", "servico_raiz",
            "latencia_ms", "rodadas", "chamadas", "falhas",
        ])
        escritor.writeheader()
        for caso in casos:
            resultado = caso["resultado"]
            diagnostico = resultado["diagnostico"]
            causa = diagnostico["causa_raiz"] or {}
            escritor.writerow({
                "id": caso["id"], "categoria": caso["categoria"], "acerto": caso["acerto"],
                "falsa_confirmacao": caso["falsa_confirmacao"], "estado": diagnostico["estado"],
                "causa": causa.get("codigo"), "servico_raiz": causa.get("servico"),
                "latencia_ms": resultado["latencia_ms"], "rodadas": resultado["rodadas"],
                "chamadas": len(resultado["chamadas"]), "falhas": ";".join(resultado["falhas"]),
            })


def main() -> int:
    parser = argparse.ArgumentParser(description="Avaliar investigações N2 no laboratório simulado.")
    parser.add_argument("--cenario", action="append", help="Avalia IDs selecionados. Padrão: todos.")
    parser.add_argument("--saida", type=Path, default=PASTA_AVALIACAO / "relatorios")
    args = parser.parse_args()
    esperados = json.loads((PASTA_AVALIACAO / "resultados_esperados.json").read_text(encoding="utf-8-sig"))
    if args.cenario:
        selecionados = set(args.cenario)
        esperados = [caso for caso in esperados if caso["id"] in selecionados]
        if selecionados != {caso["id"] for caso in esperados}:
            parser.error("Há identificadores de cenários desconhecidos.")

    args.saida.mkdir(parents=True, exist_ok=True)
    momento = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    destino = args.saida / f"n2-{momento}-{uuid4().hex[:6]}"
    casos = []
    print(f"Relatório: {destino.with_suffix('.json')}", flush=True)
    with TemporaryDirectory() as pasta:
        banco = BancoDados(Path(pasta) / "avaliacao.db")
        provedor = EmbeddingOllama()
        indexar_documentos(banco, provedor)
        for esperado in esperados:
            simulador = InfraestruturaSimulada.carregar(esperado["id"])
            executor = ExecutorFerramentas(
                banco, ContextoUsuario("avaliacao-n2", "consulta"),
                simulador=simulador, provedor_embeddings=provedor,
            )
            resultado = investigar(simulador.relato, executor)
            caso = avaliar_resultado(resultado, esperado, simulador)
            casos.append(caso)
            salvar(destino, casos)
            print(
                f"{esperado['id']} | {'ACERTO' if caso['acerto'] else 'ERRO'} | "
                f"{resultado.diagnostico['estado']} | {len(resultado.chamadas)} ferramentas | "
                f"{resultado.latencia_ms / 1000:.1f}s | {resultado.falhas}",
                flush=True,
            )
    print(json.dumps(consolidar(casos), ensure_ascii=False, indent=2), flush=True)
    return 0 if len(casos) == len(esperados) and all(caso["acerto"] for caso in casos) else 1


if __name__ == "__main__":
    raise SystemExit(main())
