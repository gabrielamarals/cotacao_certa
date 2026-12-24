"""Servidor MCP stdio: somente as três consultas aprovadas, sem shell ou escrita."""
import asyncio

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from contrato_mcp import DESCRICOES, SERVIDOR, esquema, validar_argumentos, validar_resultado
from incidentes import ErroIncidente
from infraestrutura_real import InfraestruturaReal


def criar_servidor(fonte=None):
    # A injeção é interna ao Python para testes; não é um argumento MCP.
    fonte = fonte if fonte is not None else InfraestruturaReal()
    servidor = Server(SERVIDOR)

    @servidor.list_tools()
    async def listar():
        return [types.Tool(name=nome, description=descricao, inputSchema=esquema(nome),
                           annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                                              idempotentHint=True, openWorldHint=False))
                for nome, descricao in DESCRICOES.items()]

    @servidor.call_tool()
    async def chamar(nome, argumentos):
        try:
            validar_argumentos(nome, argumentos)
            dados = await asyncio.to_thread(getattr(fonte, nome), **argumentos)
            return validar_resultado(nome, argumentos["servico"], dados)
        except ErroIncidente as erro:
            # O cliente interpreta somente códigos conhecidos e nunca usa este texto como evidência.
            return types.CallToolResult(content=[types.TextContent(type="text", text=erro.resultado["erro"])],
                                        structuredContent=erro.resultado, isError=True)

    return servidor


async def executar_servidor(fonte=None):
    servidor = criar_servidor(fonte)
    async with stdio_server() as (leitura, escrita):
        await servidor.run(leitura, escrita, servidor.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(executar_servidor())
