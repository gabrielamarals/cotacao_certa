"""Compara os resultados N2 da V0.6 com a baseline congelada da V0.5."""

import argparse
import json
from pathlib import Path

BASELINE = Path(__file__).with_name("avaliacao") / "baseline_v05.json"


def ler(caminho):
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def comparar(baseline: dict, atual: dict) -> dict:
    anteriores = {caso["id"]: caso for caso in baseline["casos"]}
    recentes = {caso["id"]: caso for caso in atual["casos"]}
    faltantes = sorted(anteriores.keys() - recentes.keys())
    regressoes = sorted(id_ for id_ in anteriores.keys() & recentes.keys()
                        if anteriores[id_]["acerto"] and not recentes[id_]["acerto"])
    medidas = {}
    for chave in ("total", "acertos", "taxa_acerto_pct", "falsas_confirmacoes", "latencia_media_ms",
                  "latencia_p50_ms", "latencia_p95_ms", "chamadas_total", "chamadas_media", "chamadas_max"):
        antes, depois = baseline["resumo"][chave], atual["resumo"][chave]
        medidas[chave] = {"v05": antes, "v06": depois, "delta": round(depois - antes, 2)}
        if chave.startswith("latencia") and antes:
            medidas[chave]["delta_pct"] = round((depois / antes - 1) * 100, 2)
    return {
        "aprovada": not faltantes and not regressoes and set(anteriores) == set(recentes)
                    and len(atual["casos"]) == len(anteriores) and atual["resumo"]["falsas_confirmacoes"] == 0
                    and atual["resumo"]["acertos"] >= baseline["resumo"]["acertos"],
        "faltantes": faltantes, "regressoes": regressoes, "medidas": medidas,
        "falhas_v05": baseline["resumo"]["falhas"], "falhas_v06": atual["resumo"]["falhas"],
        "casos": [{"id": id_, "acerto_v05": anteriores[id_]["acerto"], "acerto_v06": recentes[id_]["acerto"],
                   "latencia_v05_ms": anteriores[id_]["latencia_ms"], "latencia_v06_ms": recentes[id_]["resultado"]["latencia_ms"],
                   "chamadas_v05": anteriores[id_]["chamadas"], "chamadas_v06": len(recentes[id_]["resultado"]["chamadas"])}
                  for id_ in sorted(anteriores.keys() & recentes.keys())],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--simulado", type=Path, required=True)
    parser.add_argument("--real", type=Path, required=True)
    parser.add_argument("--saida", type=Path, help="Salva a comparação estruturada.")
    args = parser.parse_args()
    baseline, simulado, real = ler(args.baseline), ler(args.simulado), ler(args.real)
    resultado = {"baseline_commit": baseline["commit"],
                 "simulado": comparar(baseline["avaliacao_simulada"], simulado),
                 "real": comparar(baseline["avaliacao_real"], real),
                 "restauracao_real": bool((real.get("restauracao") or {}).get("aprovada"))}
    if args.saida:
        args.saida.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({nome: resultado[nome]["medidas"] for nome in ("simulado", "real")}, ensure_ascii=False, indent=2))
    return int(not (resultado["simulado"]["aprovada"] and resultado["real"]["aprovada"] and resultado["restauracao_real"]))


if __name__ == "__main__":
    raise SystemExit(main())
