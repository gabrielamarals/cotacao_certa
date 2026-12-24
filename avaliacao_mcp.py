"""Comparação controlada da V0.6.1 (HTTP direto) e V0.7 (MCP stdio).

Usa um observador HTTP de teste isolado em porta efêmera, o servidor MCP real,
o mesmo grafo/validador e respostas de modelo/embeddings fixas. Não usa Ollama
ou Docker; portanto, não é um benchmark de inferência ou do laboratório real.
"""
import argparse
import json
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit, parse_qs

import httpx
from mcp import StdioServerParameters
from ollama import ChatResponse

from autorizacao import ContextoUsuario
from cliente_mcp import ClienteMCP, InfraestruturaMCP
from database import BancoDados
from embeddings import IdentidadeModelo
from infraestrutura_real import InfraestruturaReal
from investigacao import investigar
from rag import indexar_documentos
from tools import ExecutorFerramentas

RELATO = "ERP apresenta erro ou lentidão"
CASOS = {
    "normal": (200, 1, 15, None, None, []),
    "banco": (503, 0, 4000, "DB_OPERATION_FAILED", "banco_erp_indisponivel", ["banco_erp", "erp"]),
    "latencia": (200, 1, 810, "APPLICATION_PROCESSING_SLOW", "processamento_lento_erp", ["erp"]),
    "erro_http": (500, 1, 15, "HTTP_INTERNAL_ERROR", "erro_http_erp", ["erp"]),
}


def amostra(caso):
    http, banco, duracao, evento, _, _ = CASOS[caso]
    momento = datetime.now(timezone.utc) - timedelta(seconds=1)
    horario = momento.isoformat()
    logs = [{"evento": "HTTP_REQUEST", "timestamp": horario, "servico": "erp", "rota": "/pedidos",
             "duracao_ms": duracao, "status_http": http, "request_id": "req-teste"}]
    if evento:
        logs.append({"evento": evento, "timestamp": horario, "servico": "erp", "rota": "/pedidos",
                     "duracao_ms": duracao, "operacao": "listar_pedidos", "request_id": "req-teste"})
    metricas = {"observador_scrape_up": 1, "erp_scrape_up": 1,
                "sonda_erp_observado_em_unix": momento.timestamp(),
                "sonda_postgres_observado_em_unix": momento.timestamp(),
                "sonda_erp_status_http": http, "sonda_erp_duracao_seg": duracao / 1000,
                "sonda_postgres_up": banco, "erp_latencia_p95_seg": duracao / 1000,
                "taxa_erros_5xx_pct": 100 if http >= 500 else 0}
    return {
        "/estado": {"servicos": {
            "erp": {"estado": "disponivel" if http == 200 else "degradado", "atual": True,
                    "observado_em": horario, "status_http": http, "duracao_ms": duracao},
            "banco_erp": {"estado": "disponivel" if banco else "indisponivel", "atual": True,
                          "observado_em": horario}}},
        "/logs": {"logs": logs},
        "/metricas": {"metricas": [{"nome": n, "valor": v, "avaliado_em": horario}
                                   for n, v in metricas.items()]},
    }


@contextmanager
def observador_teste(caso):
    dados = amostra(caso)
    requisicoes = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            requisicoes.append(url.path)
            query = parse_qs(url.query)
            if (url.path not in dados or (url.path == "/logs" and
                    (query.get("limite") != ["100"] or "desde" not in query))
                    or (url.path == "/metricas" and query.get("janela") != ["30"])):
                self.send_error(400)
                return
            corpo = json.dumps({"laboratorio": "resolveai-v05", **dados[url.path]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *args):
            pass

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{servidor.server_port}", requisicoes
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join()


def cliente_teste(url):
    # Apenas neste avaliador: subprocesso real com adaptador apontado à fixture.
    script = ("import asyncio,sys,httpx; from servidor_mcp import executar_servidor; "
              "from infraestrutura_real import InfraestruturaReal; "
              "asyncio.run(executar_servidor(InfraestruturaReal(httpx.Client(base_url=sys.argv[1], "
              "trust_env=False))))")
    return ClienteMCP(StdioServerParameters(command=sys.executable, args=["-c", script, url],
                                           cwd=str(Path(__file__).resolve().parent)))


class ModeloFixo:
    def __init__(self):
        self.chamadas = 0

    def chat(self, **kwargs):
        self.chamadas += 1
        if self.chamadas == 1:
            return ChatResponse(message={"role": "assistant", "tool_calls": [{"function": {
                "name": "consultar_status_servico", "arguments": {"servico": "erp"}}}]})
        return ChatResponse(message={"role": "assistant", "content": '{"hipoteses":[],"proximos_passos":[]}' })


class EmbeddingsFixos:
    def identidade(self):
        return IdentidadeModelo("fixture-mcp", "fixture-v1")

    def documentos(self, documentos):
        servicos = ("vpn", "erp", "internet", "e-mail")
        return [[float(s in titulo.casefold()) for s in servicos] for titulo, _ in documentos]

    def consulta(self, texto):
        return [0., 1., 0., 0.]


def executar_caso(caso, transporte, url):
    with TemporaryDirectory() as pasta, httpx.Client(base_url=url, trust_env=False) as http:
        banco = BancoDados(Path(pasta) / "teste.db")
        provedor = EmbeddingsFixos()
        indexar_documentos(banco, provedor)
        fonte = InfraestruturaReal(http) if transporte == "local" else InfraestruturaMCP(cliente_teste(url))
        executor = ExecutorFerramentas(banco, ContextoUsuario("avaliacao-fixture", "consulta"),
                                       provedor_embeddings=provedor, infraestrutura_real=fonte)
        resultado = investigar(RELATO, executor, ModeloFixo())
        diag = resultado.diagnostico
        with banco.transacao() as conexao:
            auditoria = [dict(linha) for linha in conexao.execute(
                "SELECT ferramenta, evento, cenario, referencias, duracao_ms FROM auditoria "
                "WHERE solicitacao_id=? ORDER BY id", (resultado.id,))]
        return {"transporte": transporte, "latencia_ms": resultado.latencia_ms,
                "causa": (diag["causa_raiz"] or {}).get("codigo"), "estado": diag["estado"],
                "causa_evidencias": (diag["causa_raiz"] or {}).get("evidencias", []),
                "rodadas": resultado.rodadas,
                "afetados": sorted(diag["servicos_afetados"]), "falhas": resultado.falhas,
                "evidencias": diag["evidencias"], "fontes_rag": diag["fontes_rag"],
                "chamadas": resultado.chamadas, "auditoria": auditoria}


def comparar():
    pares = []
    for nome, (_, _, _, _, causa, afetados) in CASOS.items():
        with observador_teste(nome) as (url, requisicoes):
            local = executar_caso(nome, "local", url)
            mcp = executar_caso(nome, "mcp", url)
            campos = ("causa", "estado", "afetados", "falhas", "fontes_rag")
            parity = all(local[c] == mcp[c] for c in campos)
            def evidencias(r):
                # O horário da aresta de topologia é gerado durante a consulta,
                # não faz parte da amostra fixa do observador.
                return {e["id"]: {k: v for k, v in e.items()
                                  if not (e["tipo"] == "dependencia" and k == "horario")}
                        for e in r["evidencias"]}
            iguais = evidencias(local) == evidencias(mcp)
            criterios = []
            for r in (local, mcp):
                observadas = evidencias(r)
                citadas = r["causa_evidencias"]
                fundamento = (not causa or (all(e in observadas for e in citadas)
                    and {"status", "log", "metrica"} <= {observadas[e]["tipo"] for e in citadas}))
                criterios.append(r["causa"] == causa
                    and r["estado"] == ("confirmada" if causa else "inconclusiva")
                    and r["afetados"] == sorted(afetados) and not r["falhas"]
                    and bool(r["fontes_rag"]) and fundamento
                    and r["rodadas"] <= 8 and len(r["chamadas"]) <= 16)
            acerto = parity and iguais and all(criterios)
            pares.append({"caso": nome, "acerto": acerto, "mesmas_evidencias": iguais,
                          "rotas_observador": requisicoes, "local": local, "mcp": mcp})
            print(f"{nome}: {'OK' if acerto else 'FALHA'} | HTTP {local['latencia_ms']:.1f} ms | "
                  f"MCP {mcp['latencia_ms']:.1f} ms | {mcp['causa']}", flush=True)
    return {"ambiente": "fixture HTTP local; MCP stdio real; modelo e embeddings fixos",
            "comparador": "HTTP direto preservado da V0.6.1, no grafo atual",
            "acertos": sum(p["acerto"] for p in pares), "total": len(pares),
            "media_local_ms": round(mean(p["local"]["latencia_ms"] for p in pares), 2),
            "media_mcp_ms": round(mean(p["mcp"]["latencia_ms"] for p in pares), 2), "casos": pares}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path)
    args = parser.parse_args()
    resultado = comparar()
    if args.saida:
        args.saida.write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    raise SystemExit(int(resultado["acertos"] != resultado["total"]))
