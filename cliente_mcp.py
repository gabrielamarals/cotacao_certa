"""Cliente MCP com catálogo fechado e alternância explícita do transporte."""
import asyncio
import anyio
import sys
import unicodedata
from datetime import timedelta
from pathlib import Path
from time import monotonic

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from contrato_mcp import DESCRICOES, SERVIDOR, esquema, validar_argumentos, validar_resultado
from incidentes import ErroIncidente
from infraestrutura_real import InfraestruturaReal
from normalizacao import normalizar_texto

TIMEOUT_MCP = 5
ERROS_REMOTOS = {
    "monitoramento_indisponivel": "O servidor MCP não conseguiu consultar o observador.",
    "monitoramento_invalido": "O servidor MCP rejeitou evidências inválidas.",
    "limite_tempo": "O orçamento de execução terminou.",
}


class ClienteMCP:
    def __init__(self, parametros=None):
        # Não aceite comandos, URLs ou parâmetros de subprocesso fornecidos pelo modelo.
        pasta = Path(__file__).resolve().parent
        self.parametros = parametros if parametros is not None else StdioServerParameters(
            command=sys.executable, args=[str(pasta / "servidor_mcp.py")], cwd=str(pasta))

    @staticmethod
    def _invalido():
        return ErroIncidente("monitoramento_invalido", "Catálogo ou resposta MCP inválidos.")

    async def _sessao(self, nome, argumentos, timeout):
        async with stdio_client(self.parametros) as (leitura, escrita):
            async with ClientSession(leitura, escrita, read_timeout_seconds=timedelta(seconds=timeout)) as sessao:
                inicial = await sessao.initialize()
                if inicial.serverInfo.name != SERVIDOR:
                    raise self._invalido()
                lista = await sessao.list_tools()
                catalogo = {t.name: t for t in lista.tools}
                if (lista.nextCursor is not None or len(lista.tools) != len(DESCRICOES)
                        or set(catalogo) != set(DESCRICOES)
                        or any(t.inputSchema != esquema(n) or not t.annotations
                               or t.annotations.readOnlyHint is not True or t.annotations.destructiveHint is not False
                               for n, t in catalogo.items())):
                    raise self._invalido()
                if nome is None:
                    return sorted(catalogo)
                resposta = await sessao.call_tool(nome, argumentos)
                if resposta.isError:
                    dados = resposta.structuredContent
                    codigo = dados.get("codigo") if isinstance(dados, dict) and dados.get("ok") is False else None
                    if isinstance(codigo, str) and codigo in ERROS_REMOTOS:
                        raise ErroIncidente(codigo, ERROS_REMOTOS[codigo])
                    raise self._invalido()
                return validar_resultado(nome, argumentos["servico"], resposta.structuredContent)

    async def _com_prazo(self, nome, argumentos, timeout):
        with anyio.fail_after(timeout):
            return await self._sessao(nome, argumentos, timeout)

    def _executar(self, nome=None, argumentos=None, *, prazo=None):
        restante = TIMEOUT_MCP if prazo is None else min(TIMEOUT_MCP, prazo - monotonic())
        if restante <= 0:
            raise ErroIncidente("limite_tempo", "O orçamento da investigação terminou.")
        try:
            retorno = asyncio.run(self._com_prazo(nome, argumentos, restante))
            if prazo is not None and monotonic() >= prazo:
                raise ErroIncidente("limite_tempo", "O orçamento da investigação terminou.")
            return retorno
        except ErroIncidente:
            raise
        except ExceptionGroup as grupo:
            # Os task groups do SDK encapsulam erros de protocolo e de transporte.
            erros = []
            def coletar(erro):
                if isinstance(erro, ExceptionGroup):
                    for filho in erro.exceptions:
                        coletar(filho)
                else:
                    erros.append(erro)
            coletar(grupo)
            for erro in erros:
                if isinstance(erro, ErroIncidente):
                    raise erro from None
            raise ErroIncidente("monitoramento_indisponivel", "Sessão MCP interrompida ou indisponível.") from None
        except TimeoutError:
            codigo = "limite_tempo" if prazo is not None and monotonic() >= prazo else "monitoramento_indisponivel"
            raise ErroIncidente(codigo, "Tempo da consulta MCP esgotado.") from None
        except Exception:
            raise ErroIncidente("monitoramento_indisponivel", "Não foi possível consultar o servidor MCP.") from None

    def descobrir(self, *, prazo=None):
        return self._executar(prazo=prazo)

    def consultar(self, nome, servico, *, prazo=None):
        argumentos = {"servico": servico}
        validar_argumentos(nome, argumentos)
        return self._executar(nome, argumentos, prazo=prazo)


class InfraestruturaMCP(InfraestruturaReal):
    # Fonte distinta na auditoria e nos checkpoints, mesma infraestrutura física.
    id = "LAB-REAL-MCP"

    def __init__(self, cliente_mcp=None):
        super().__init__()
        self.mcp = cliente_mcp if cliente_mcp is not None else ClienteMCP()

    def _consultar(self, rota, **parametros):
        # Impede uma regressão futura de consultar HTTP diretamente neste modo.
        raise ErroIncidente("monitoramento_indisponivel", "Modo MCP não permite acesso HTTP direto.")

    def _remoto(self, nome, servico):
        if (not isinstance(servico, str) or not servico.strip() or len(servico) > 100
                or any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in servico)):
            raise ErroIncidente("argumentos_invalidos", "Serviço inválido.")
        codigo = ("todos" if nome == "consultar_status_servico" and normalizar_texto(servico) == "todos"
                  else self.resolver_servico(servico))
        return self.mcp.consultar(nome, codigo, prazo=self.prazo)

    def consultar_status_servico(self, servico):
        return self._remoto("consultar_status_servico", servico)

    def consultar_logs(self, servico):
        return self._remoto("consultar_logs", servico)

    def consultar_metricas(self, servico):
        return self._remoto("consultar_metricas", servico)
