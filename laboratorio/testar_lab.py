"""Verificação ponta a ponta do laboratório Docker. Sem participação do agente de IA."""

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from laboratorio.erp import IDENTIDADE_LAB
from laboratorio.operar import (
    DockerLaboratorio, ERP_URL, OBSERVADOR_URL, PASTA_LAB,
    ErroLaboratorio, consultar_estado,
)
from laboratorio.telemetria import agora_utc


CENARIOS = (
    {"nome": "normal", "status_http": 200, "banco": 1, "pronto": 200},
    {"nome": "banco", "status_http": 503, "banco": 0, "pronto": 503},
    {"nome": "latencia", "status_http": 200, "banco": 1, "pronto": 200},
    {"nome": "erro_http", "status_http": 500, "banco": 1, "pronto": 200},
)
TOTAL_REQUISICOES = 8


def exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise ErroLaboratorio(mensagem)


def consultar_metricas(cliente: httpx.Client) -> dict[str, float | None]:
    resposta = cliente.get(f"{OBSERVADOR_URL}/metricas", params={"janela": 30})
    resposta.raise_for_status()
    dados = resposta.json()
    exigir(dados.get("laboratorio") == IDENTIDADE_LAB, "Resposta de métricas fora do laboratório.")
    return {item["nome"]: item["valor"] for item in dados["metricas"]}


def _pedido(cliente: httpx.Client) -> tuple[int, float, dict]:
    inicio = time.perf_counter()
    resposta = cliente.get(f"{ERP_URL}/pedidos")
    duracao = (time.perf_counter() - inicio) * 1000
    exigir(resposta.headers.get("X-ResolveAI-Lab") == IDENTIDADE_LAB, "O ERP acessado não pertence ao laboratório.")
    return resposta.status_code, duracao, resposta.json()


def _aguardar_metricas(
    cliente: httpx.Client, cenario: dict, contador_antes: float | None, desde: float,
    timeout: float = 45,
) -> dict:
    prazo = time.monotonic() + timeout
    contador_nome = f"pedidos_{cenario['status_http']}_total"
    ultimas = {}
    while time.monotonic() < prazo:
        try:
            ultimas = consultar_metricas(cliente)
            contador = ultimas.get(contador_nome)
            erp_recente = (ultimas.get("sonda_erp_observado_em_unix") or 0) >= desde
            banco_recente = (ultimas.get("sonda_postgres_observado_em_unix") or 0) >= desde
            contador_aumentou = (
                contador is not None and contador >= (contador_antes or 0) + TOTAL_REQUISICOES
            )
            latencia_ok = cenario["nome"] != "latencia" or (
                (ultimas.get("sonda_erp_duracao_seg") or 0) >= 0.7
                and (ultimas.get("erp_latencia_p95_seg") or 0) >= 0.5
            )
            if (
                contador_aumentou and erp_recente and banco_recente and latencia_ok
                and ultimas.get("erp_scrape_up") == 1
                and ultimas.get("observador_scrape_up") == 1
                and ultimas.get("sonda_erp_status_http") == cenario["status_http"]
                and ultimas.get("sonda_postgres_up") == cenario["banco"]
                and ultimas.get("erp_db_up") == cenario["banco"]
            ):
                return ultimas
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        time.sleep(2)
    raise ErroLaboratorio(f"Prometheus não corroborou o cenário {cenario['nome']} no prazo. Últimas métricas: {ultimas}")


def validar_cenario(docker: DockerLaboratorio, cliente: httpx.Client, cenario: dict) -> dict:
    docker.restaurar()
    metricas_antes = consultar_metricas(cliente)
    contador_nome = f"pedidos_{cenario['status_http']}_total"
    desde = time.time()
    if cenario["nome"] != "normal":
        docker.aplicar_falha(cenario["nome"])

    statuses, duracoes = [], []
    for _ in range(TOTAL_REQUISICOES):
        status, duracao, corpo = _pedido(cliente)
        statuses.append(status)
        duracoes.append(duracao)
        if status == 200:
            exigir(len(corpo.get("pedidos", [])) >= 3, "Pedidos iniciais ausentes.")
        time.sleep(0.2)
    exigir(all(status == cenario["status_http"] for status in statuses),
           f"Códigos HTTP observados: {statuses}")
    if cenario["nome"] == "latencia":
        exigir(statistics.median(duracoes) >= 700, "O atraso real não apareceu nas requisições.")

    vivo = cliente.get(f"{ERP_URL}/health/live")
    pronto = cliente.get(f"{ERP_URL}/health/ready")
    exigir(vivo.status_code == 200, "O ERP deixou de responder ao health check de processo.")
    exigir(pronto.status_code == cenario["pronto"], f"Readiness retornou {pronto.status_code}.")
    metricas = _aguardar_metricas(cliente, cenario, metricas_antes.get(contador_nome), desde)

    resposta_logs = cliente.get(
        f"{OBSERVADOR_URL}/logs",
        params={"limite": 100, "desde": datetime.fromtimestamp(desde, timezone.utc).isoformat()},
    )
    resposta_logs.raise_for_status()
    dados_logs = resposta_logs.json()
    exigir(dados_logs.get("laboratorio") == IDENTIDADE_LAB, "Resposta de logs fora do laboratório.")
    logs = dados_logs["logs"]
    logs_pedidos = [
        log for log in logs if log.get("evento") == "HTTP_REQUEST"
        and log.get("rota") == "/pedidos" and log.get("status_http") == cenario["status_http"]
    ]
    exigir(len(logs_pedidos) >= TOTAL_REQUISICOES, "Logs de requisição insuficientes.")
    if cenario["nome"] == "banco":
        exigir(any(log.get("evento") == "DB_OPERATION_FAILED" for log in logs), "Log de erro no banco ausente.")
    if cenario["nome"] == "erro_http":
        exigir(any(log.get("evento") == "HTTP_INTERNAL_ERROR" for log in logs), "Log de erro HTTP 500 ausente.")
    if cenario["nome"] == "latencia":
        exigir(any(log.get("duracao_ms", 0) >= 700 for log in logs_pedidos), "Log de latência ausente.")

    return {
        "cenario": cenario["nome"], "esperado": cenario, "aprovado": True,
        "observado": {
            "status_http": statuses, "latencia_mediana_ms": round(statistics.median(duracoes), 2),
            "pronto": pronto.status_code, "estado": consultar_estado(cliente),
            "metricas": metricas, "logs_requisicoes": len(logs_pedidos),
            "exemplos_logs": logs_pedidos[:2],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validação real do laboratório ResolveAI 0.5 — fase 1")
    parser.add_argument("--saida", type=Path, help="Arquivo JSON de resultados.")
    args = parser.parse_args()
    saida = args.saida or PASTA_LAB / "resultados" / f"fase1-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.json"
    saida.parent.mkdir(parents=True, exist_ok=True)
    relatorio = {"inicio": agora_utc(), "cenarios": [], "restauracao": None}
    docker = None
    projeto_validado = False
    try:
        docker = DockerLaboratorio()
        exigir(bool(docker.validar_projeto()), "Inicie o laboratório primeiro com laboratorio.operar iniciar.")
        projeto_validado = True
        with httpx.Client(timeout=8, trust_env=False) as cliente:
            # Confirma que os serviços locais respondem com a identidade esperada.
            docker.restaurar()
            for cenario in CENARIOS:
                try:
                    resultado = validar_cenario(docker, cliente, cenario)
                    print(f"{cenario['nome']} | APROVADO | {resultado['observado']['latencia_mediana_ms']} ms", flush=True)
                except (ErroLaboratorio, httpx.HTTPError, ValueError, KeyError) as erro:
                    resultado = {"cenario": cenario["nome"], "esperado": cenario, "aprovado": False, "erro": str(erro)}
                    print(f"{cenario['nome']} | FALHA | {erro}", flush=True)
                relatorio["cenarios"].append(resultado)
                saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    except (ErroLaboratorio, httpx.HTTPError, ValueError) as erro:
        relatorio["erro_execucao"] = str(erro)
        print(f"Execução interrompida: {erro}", flush=True)
    finally:
        if docker is not None and projeto_validado:
            try:
                relatorio["restauracao"] = {"aprovada": True, "estado": docker.restaurar()}
                print("Laboratório restaurado e saudável.", flush=True)
            except (ErroLaboratorio, httpx.HTTPError, ValueError) as erro:
                relatorio["restauracao"] = {"aprovada": False, "erro": str(erro)}
                print(f"Falha na restauração: {erro}", flush=True)
        relatorio["fim"] = agora_utc()
        relatorio["aprovados"] = sum(caso["aprovado"] for caso in relatorio["cenarios"])
        saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Relatório: {saida}", flush=True)
    aprovado = (
        relatorio["aprovados"] == len(CENARIOS)
        and relatorio["restauracao"] is not None and relatorio["restauracao"]["aprovada"]
    )
    return 0 if aprovado else 1


if __name__ == "__main__":
    raise SystemExit(main())
