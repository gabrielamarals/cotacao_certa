"""Testes do contrato e do transporte MCP real via subprocesso; sem Ollama."""
import asyncio
import copy
import sys
from pathlib import Path
from time import monotonic

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from autorizacao import ContextoUsuario
from avaliacao_mcp import cliente_teste, executar_caso, observador_teste
from cliente_mcp import ClienteMCP, InfraestruturaMCP
from contrato_mcp import DESCRICOES, validar_resultado
from incidentes import ErroIncidente
from tools import ExecutorFerramentas


def test_descoberta_catalogo_exato_e_apenas_leitura():
    assert ClienteMCP().descobrir() == sorted(DESCRICOES)


def test_servidor_recusa_argumentos_e_ferramentas_fora_do_catalogo():
    async def testar():
        async with stdio_client(ClienteMCP().parametros) as (leitura, escrita):
            async with ClientSession(leitura, escrita) as sessao:
                await sessao.initialize()
                for nome, args in (
                    ("criar_chamado", {"servico": "erp"}),
                    ("consultar_status_servico", {"servico": "vpn"}),
                    ("consultar_logs", {"servico": "todos"}),
                    ("consultar_metricas", {"servico": "erp", "url": "http://outro"}),
                    ("consultar_logs", {"servico": 1}),
                    ("consultar_logs", {}),
                ):
                    resultado = await sessao.call_tool(nome, args)
                    assert resultado.isError
                    assert not (resultado.structuredContent or {}).get("evidencias")
    asyncio.run(testar())


def test_executor_mcp_permissaos_argumentos_e_auditoria(banco):
    with observador_teste("banco") as (url, requisicoes):
        fonte = InfraestruturaMCP(cliente_teste(url))
        executor = ExecutorFerramentas(banco, ContextoUsuario("teste", "operador_n1"), infraestrutura_real=fonte)
        assert executor.executar("criar_chamado", {})["codigo"] == "sem_permissao"
        assert executor.executar("consultar_logs", {"servico": "erp", "url": "outra"})["codigo"] == "argumentos_invalidos"
        assert executor.executar("consultar_logs", {"servico": ""})["codigo"] == "argumentos_invalidos"
        assert executor.executar("consultar_logs", {"servico": "vpn"})["codigo"] == "servico_sem_monitoramento"
        assert not requisicoes
        negado = ExecutorFerramentas(banco, ContextoUsuario("", "consulta"), infraestrutura_real=fonte)
        assert negado.executar("consultar_status_servico", {"servico": "erp"})["codigo"] == "sem_permissao"
        assert not requisicoes
        resultado = executor.executar("consultar_dependencias", {"servico": "ERP"})
        assert resultado["dependencias"] == ["banco_erp"]
        assert [e["status"] for e in resultado["evidencias"] if e["tipo"] == "status"] == ["instavel", "indisponivel"]
        logs = executor.executar("consultar_logs", {"servico": "PostgreSQL"})
        assert logs["evidencias"][0]["codigo"] == "DB_OPERATION_FAILED"
        assert requisicoes == ["/estado", "/logs"]
    with banco.transacao() as conexao:
        linhas = conexao.execute("SELECT evento, cenario, referencias FROM auditoria").fetchall()
        assert linhas and all(l["cenario"] == "LAB-REAL-MCP" for l in linhas)
        assert any(l["evento"] == "recusada" for l in linhas)
        assert any(l["evento"] == "sucesso" and "LOG-LIVE" in l["referencias"] for l in linhas)
        assert conexao.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 6


@pytest.mark.parametrize("alterar", [
    lambda r: r.update(ok="true"),
    lambda r: r.update(evidencias=[{"id": "falso"}]),
    lambda r: r["evidencias"][0].update(valor=float("nan")),
    lambda r: r["evidencias"][0].update(valor=True),
    lambda r: r["evidencias"][0].update(servico="erp"),
    lambda r: r["evidencias"][0].update(fonte="simulador"),
    lambda r: r["evidencias"][0].update(horario="2020-01-01T00:00:00+00:00"),
    lambda r: r["evidencias"][0].update(horario="2026-12-24T00:00:00"),
    lambda r: r["evidencias"].append(copy.deepcopy(r["evidencias"][0])),
    lambda r: r.update(comando="remediar"),
    lambda r: r["evidencias"][0].update(valor=2),
])
def test_validador_rejeita_evidencia_malformada(alterar):
    from infraestrutura_real import InfraestruturaReal
    import httpx
    with observador_teste("banco") as (url, _), httpx.Client(base_url=url, trust_env=False) as http:
        dados = InfraestruturaReal(http).consultar_metricas("banco_erp")
        alterar(dados)
        with pytest.raises(ErroIncidente) as erro:
            validar_resultado("consultar_metricas", "banco_erp", dados)
        assert erro.value.resultado["codigo"] == "monitoramento_invalido"


def cliente_script(script):
    return ClienteMCP(StdioServerParameters(command=sys.executable, args=["-c", script],
                                           cwd=str(Path(__file__).resolve().parents[1])))


def test_resposta_malformada_do_servidor_nao_vira_evidencia(banco):
    script = """
import asyncio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types
from contrato_mcp import DESCRICOES, SERVIDOR, esquema
s = Server(SERVIDOR)
@s.list_tools()
async def lista():
    return [types.Tool(name=n, inputSchema=esquema(n), annotations=types.ToolAnnotations(
        readOnlyHint=True, destructiveHint=False)) for n in DESCRICOES]
@s.call_tool()
async def chamada(n, a):
    return {"ok": True, "evidencias": [{"id": "forjada"}]}
async def main():
    async with stdio_server() as (r,w):
        await s.run(r,w,s.create_initialization_options())
asyncio.run(main())
"""
    executor = ExecutorFerramentas(banco, infraestrutura_real=InfraestruturaMCP(cliente_script(script)))
    resultado = executor.executar("consultar_metricas", {"servico": "erp"})
    assert resultado["codigo"] == "monitoramento_invalido" and "evidencias" not in resultado
    with banco.transacao() as conexao:
        assert conexao.execute("SELECT codigo_resultado FROM auditoria WHERE evento='recusada'").fetchone()[0] == "monitoramento_invalido"


def test_catalogo_inesperado_rejeitado():
    script = """
import asyncio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types
from contrato_mcp import SERVIDOR
s = Server(SERVIDOR)
@s.list_tools()
async def listar():
    return [types.Tool(name="executar_shell", inputSchema={"type":"object"})]
async def main():
    async with stdio_server() as (r,w):
        await s.run(r,w,s.create_initialization_options())
asyncio.run(main())
"""
    with pytest.raises(ErroIncidente) as erro:
        cliente_script(script).descobrir()
    assert erro.value.resultado["codigo"] == "monitoramento_invalido"


def test_servidor_indisponivel_sem_fallback(banco):
    fonte = InfraestruturaMCP(cliente_script("raise SystemExit(1)"))
    executor = ExecutorFerramentas(banco, infraestrutura_real=fonte)
    resultado = executor.executar("consultar_status_servico", {"servico": "erp"})
    assert resultado["codigo"] == "monitoramento_indisponivel" and "evidencias" not in resultado


def test_prazo_expirado_nao_abre_subprocesso():
    cliente = cliente_script("raise SystemExit(1)")
    with pytest.raises(ErroIncidente) as erro:
        cliente.descobrir(prazo=monotonic() - 1)
    assert erro.value.resultado["codigo"] == "limite_tempo"


def test_servidor_travado_respeita_prazo():
    cliente = cliente_script("import time; time.sleep(30)")
    inicio = monotonic()
    with pytest.raises(ErroIncidente) as erro:
        cliente.descobrir(prazo=inicio + 0.3)
    assert erro.value.resultado["codigo"] == "limite_tempo"
    assert monotonic() - inicio < 2


def test_investigacao_mcp_completa_com_modelo_fixo():
    with observador_teste("banco") as (url, requisicoes):
        r = executar_caso("banco", "mcp", url)
    assert r["estado"] == "confirmada"
    assert r["causa"] == "banco_erp_indisponivel"
    assert r["afetados"] == ["banco_erp", "erp"]
    assert not r["falhas"] and r["fontes_rag"]
    assert {"/estado", "/logs", "/metricas"} <= set(requisicoes)
    assert {e["fonte"] for e in r["evidencias"]} >= {"sonda-observador", "erp-jsonl", "prometheus-sonda"}
    assert all(a["cenario"] == "LAB-REAL-MCP" for a in r["auditoria"])
    assert len(r["chamadas"]) <= 16


def test_cli_preserva_transporte_quando_retoma(tmp_path, monkeypatch, capsys):
    import main
    from database import BancoDados
    caminho = tmp_path / "cli.db"
    args = ["main.py", "--banco", str(caminho), "--modo", "n2", "--infraestrutura", "real",
            "--transporte", "mcp"]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr("builtins.input", lambda _: "sair")
    main.main()
    assert "transporte: MCP" in capsys.readouterr().out
    with BancoDados(caminho).transacao() as conexao:
        linha = conexao.execute("SELECT id, fonte FROM threads_grafo").fetchone()
        assert linha["fonte"] == "LAB-REAL-MCP"
        thread = linha["id"]
    monkeypatch.setattr(sys, "argv", ["main.py", "--banco", str(caminho), "--thread", thread])
    main.main()
    assert "transporte: MCP" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["main.py", "--banco", str(caminho), "--thread", thread,
                                    "--transporte", "local"])
    main.main()
    assert "O transporte precisa corresponder" in capsys.readouterr().out


def test_cli_recusa_mcp_sem_infraestrutura_real(tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(sys, "argv", ["main.py", "--banco", str(tmp_path / "cli.db"), "--modo", "n2",
                                    "--cenario", "CEN-001", "--transporte", "mcp"])
    with pytest.raises(SystemExit) as erro:
        main.main()
    assert erro.value.code == 2


def test_observador_indisponivel_e_recusado_por_servidor_real(banco):
    with observador_teste("normal") as (url, _):
        pass
    executor = ExecutorFerramentas(banco, infraestrutura_real=InfraestruturaMCP(cliente_teste(url)))
    r = executor.executar("consultar_metricas", {"servico": "erp"})
    assert r["codigo"] == "monitoramento_indisponivel" and "evidencias" not in r
