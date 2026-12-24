"""Avaliação do diagnóstico N2 sobre o Docker local, conduzida pelo operador."""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from autorizacao import ContextoUsuario
from avaliar import avaliar_resultado, consolidar, salvar
from database import BancoDados
from embeddings import EmbeddingOllama
from infraestrutura_real import InfraestruturaReal
from cliente_mcp import InfraestruturaMCP
from investigacao import investigar
from laboratorio.operar import DockerLaboratorio, ErroLaboratorio, PASTA_LAB, consultar_estado
from laboratorio.testar_lab import consultar_metricas
from rag import indexar_documentos
from tools import ExecutorFerramentas

RELATO = "Usuários relatam dificuldades ao consultar pedidos no ERP. Investigue as evidências atuais e determine o componente afetado."
CENARIOS = (
    {"id": "LIVE-001", "categoria": "normal", "estado": "inconclusiva", "causa": None,
     "servicos_afetados": [], "http": 200, "banco": 1, "lento": False},
    {"id": "LIVE-002", "categoria": "banco", "estado": "confirmada",
     "causa": {"codigo": "banco_erp_indisponivel", "servico": "banco_erp"},
     "servicos_afetados": ["banco_erp", "erp"], "http": 503, "banco": 0, "lento": None},
    {"id": "LIVE-003", "categoria": "latencia", "estado": "confirmada",
     "causa": {"codigo": "processamento_lento_erp", "servico": "erp"},
     "servicos_afetados": ["erp"], "http": 200, "banco": 1, "lento": True},
    {"id": "LIVE-004", "categoria": "erro_http", "estado": "confirmada",
     "causa": {"codigo": "erro_http_erp", "servico": "erp"},
     "servicos_afetados": ["erp"], "http": 500, "banco": 1, "lento": False},
)


def aguardar_falha(cliente: httpx.Client, cenario: dict, desde: float) -> dict:
    """Confirma que sondas e Prometheus já refletem a situação provocada."""
    prazo = time.monotonic() + 60
    while time.monotonic() < prazo:
        try:
            estado = consultar_estado(cliente)["servicos"]
            metricas = consultar_metricas(cliente)
            erp, banco = estado["erp"], estado["banco_erp"]
            if (
                erp.get("atual") is True and banco.get("atual") is True
                and erp.get("timestamp_unix", 0) >= desde and banco.get("timestamp_unix", 0) >= desde
                and erp.get("status_http") == cenario["http"]
                and (cenario["lento"] is None or (erp.get("duracao_ms", 0) >= 700) == cenario["lento"])
                and (banco.get("estado") == "disponivel") == bool(cenario["banco"])
                and metricas.get("erp_scrape_up") == metricas.get("observador_scrape_up") == 1
                and metricas.get("sonda_erp_status_http") == cenario["http"]
                and metricas.get("sonda_postgres_up") == cenario["banco"]
                and (metricas.get("sonda_erp_observado_em_unix") or 0) >= desde
                and (metricas.get("sonda_postgres_observado_em_unix") or 0) >= desde
            ):
                return {"estado": estado, "metricas": metricas}
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        time.sleep(2)
    raise ErroLaboratorio(f"As sondas não refletiram a condição esperada em {cenario['id']}.")


def avaliar_caso(resultado, esperado: dict, observacao: dict) -> dict:
    caso = avaliar_resultado(resultado, esperado)
    diagnostico = resultado.diagnostico
    caso["criterios"]["telemetria_real"] = (
        diagnostico.get("ambiente") == "real"
        and any(e["fonte"] == "sonda-observador" for e in diagnostico["evidencias"])
        and any(e["fonte"] == "prometheus-sonda" for e in diagnostico["evidencias"])
        and any(e["fonte"] == "erp-jsonl" for e in diagnostico["evidencias"])
    )
    caso["criterios"]["documentacao_recuperada"] = bool(diagnostico["fontes_rag"])
    caso["criterios"]["chamados_consultados"] = any(
        chamada["ferramenta"] == "buscar_chamados_abertos" and chamada["ok"] for chamada in resultado.chamadas
    )
    caso["acerto"] = all(caso["criterios"].values())
    caso["observacao_operador"] = observacao
    return caso


def main() -> int:
    parser = argparse.ArgumentParser(description="Avaliar N2 contra falhas reais do laboratório isolado")
    parser.add_argument("--saida", type=Path, default=PASTA_LAB / "resultados")
    parser.add_argument("--transporte", choices=("local", "mcp"), default="local")
    args = parser.parse_args()
    args.saida.mkdir(parents=True, exist_ok=True)
    destino = args.saida / f"n2-real-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"
    casos = []
    restauracao = None
    erro_execucao = None
    docker = None
    projeto_validado = False
    try:
        docker = DockerLaboratorio()
        if not docker.validar_projeto():
            raise ErroLaboratorio("Inicie o laboratório com laboratorio.operar iniciar.")
        projeto_validado = True
        with TemporaryDirectory() as pasta, httpx.Client(timeout=8, trust_env=False) as cliente:
            banco = BancoDados(Path(pasta) / "avaliacao.db")
            provedor = EmbeddingOllama()
            indexar_documentos(banco, provedor)
            executor = ExecutorFerramentas(banco, ContextoUsuario("avaliacao-real", "consulta"),
                                           provedor_embeddings=provedor, infraestrutura_real=InfraestruturaMCP() if args.transporte == "mcp" else InfraestruturaReal())
            for esperado in CENARIOS:
                if esperado["categoria"] == "normal":
                    docker.restaurar()
                else:
                    docker.aplicar_falha(esperado["categoria"])
                observacao = aguardar_falha(cliente, esperado, time.time())
                # O texto e o executor são iguais nos quatro casos. O gabarito permanece neste avaliador.
                resultado = investigar(RELATO, executor)
                caso = avaliar_caso(resultado, esperado, observacao)
                casos.append(caso)
                salvar(destino, casos)
                print(f"{esperado['id']} {esperado['categoria']} | {'ACERTO' if caso['acerto'] else 'ERRO'} | "
                      f"{resultado.latencia_ms / 1000:.1f}s | {len(resultado.chamadas)} ferramentas | {resultado.falhas}", flush=True)
    except (ErroLaboratorio, httpx.HTTPError, ValueError, RuntimeError) as erro:
        erro_execucao = str(erro)
        print(f"Avaliação interrompida: {erro}", flush=True)
    finally:
        if docker and projeto_validado:
            try:
                restauracao = {"aprovada": True, "estado": docker.restaurar()}
            except (ErroLaboratorio, httpx.HTTPError, ValueError) as erro:
                restauracao = {"aprovada": False, "erro": str(erro)}
        salvar(destino, casos)
        arquivo = destino.with_suffix(".json")
        relatorio = json.loads(arquivo.read_text(encoding="utf-8"))
        relatorio.update({"transporte": args.transporte, "restauracao": restauracao, "erro_execucao": erro_execucao})
        arquivo.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Relatório: {arquivo}", flush=True)
    print(json.dumps(consolidar(casos), ensure_ascii=False, indent=2), flush=True)
    return int(not (len(casos) == len(CENARIOS) and all(caso["acerto"] for caso in casos)
                    and restauracao and restauracao["aprovada"] and erro_execucao is None))


if __name__ == "__main__":
    raise SystemExit(main())
