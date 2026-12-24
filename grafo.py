"""Orquestração N1/N2 por nós e ciclos explícitos do LangGraph."""

import json
import sqlite3
from datetime import datetime
from time import monotonic, perf_counter, time
from typing import Literal

from httpx import RequestError, TimeoutException
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from ollama import Message, ResponseError
from pydantic import BaseModel, ValidationError

from agent import MAX_RODADAS, PROMPT_SISTEMA, _fundamentar_resposta, _resumo_operacional
from diagnostico import JANELA_ATUAL_REAL, PropostaDiagnostico, REGRAS, REGRAS_REAIS, formatar_diagnostico, validar_diagnostico
from embeddings import EmbeddingOllama
from escritas import EscritasDuraveis, chave_operacao, resultado_erro
from estado_grafo import ContextoGrafo, EstadoGrafo, mensagem_serializavel, mensagens_ollama
from incidentes import ErroIncidente
from procedimentos import filtrar_recuperacao, fontes_revisadas
from investigacao import (MAX_CHAMADAS_N2, MAX_RODADAS_N2, MODELO, PROMPT_N2, PROMPT_N2_REAL,
                          PlanoConsultas, _chat, _codigo_falha)

MAX_CHAMADAS_N1 = 16
LIMITE_GRAFO = 128
ESCRITAS = {"criar_chamado", "adicionar_observacao"}


class Rota(BaseModel):
    rota: Literal["n1", "n2", "esclarecer"]


def reservar(estado: EstadoGrafo, contexto: ContextoGrafo, campo: Literal["rodadas", "chamadas"], limite: int):
    """Contabiliza tentativas antes do I/O, inclusive quando um nó é reexecutado."""
    if campo not in ("rodadas", "chamadas"):
        raise ValueError("Contador desconhecido.")
    executor = contexto.principal
    with executor.banco.transacao(escrita=True) as conexao:
        parametros = (estado["solicitacao_id"], estado["thread_id"], executor.contexto.usuario)
        linha = conexao.execute(
            """SELECT s.rodadas, s.chamadas FROM solicitacoes_grafo s JOIN threads_grafo t ON t.id=s.thread_id
               WHERE s.id=? AND t.id=? AND t.usuario=?""", parametros,
        ).fetchone()
        if linha is None:
            raise ErroIncidente("sem_permissao", "Solicitação não pertence à sessão atual.")
        if linha[campo] >= limite:
            return None
        conexao.execute(f"UPDATE solicitacoes_grafo SET {campo}={campo}+1 WHERE id=?", (estado["solicitacao_id"],))
        return {"rodadas": linha["rodadas"] + int(campo == "rodadas"),
                "chamadas_usadas": linha["chamadas"] + int(campo == "chamadas")}


def _restante(estado):
    return estado["prazo"] - time() if estado.get("rota") == "n2" else 120


def _mensagens_modelo(estado):
    """Um histórico da V0.6 pode conter texto bruto de documentos ainda não revisados."""
    mensagens = []
    for mensagem in estado["mensagens"]:
        if mensagem.get("role") == "tool" and mensagem.get("tool_name") == "buscar_documentacao":
            try:
                dados = json.loads(mensagem["content"])
                ids = [f["id"] for f in dados["resultados"]]
            except (KeyError, TypeError, ValueError):
                ids = []
            fontes = fontes_revisadas({k: v for k, v in estado["fontes"].items() if k in ids})
            dados = {"ok": bool(fontes), "resultados": [
                {k: f[k] for k in ("id", "servico", "secao")} for f in fontes.values()
            ]}
            mensagem = {**mensagem, "content": json.dumps(dados, ensure_ascii=False)}
        mensagens.append(mensagem)
    return mensagens_ollama(mensagens)


def _chamar_modelo(estado, contexto, **kwargs):
    resposta = _chat(contexto.cliente, monotonic() + _restante(estado), model=MODELO, **kwargs)
    if estado.get("rota") == "n2" and _restante(estado) <= 0:
        raise TimeoutError("Orçamento encerrado durante a consulta ao modelo.")
    return resposta


def _falha(estado, codigo):
    return list(dict.fromkeys([*estado["falhas"], codigo]))


def _iniciar_rota(estado, contexto, rota):
    if rota == "n1":
        mensagens = [*estado["historico"]] or [{"role": "system", "content": PROMPT_SISTEMA}]
    else:
        real = contexto.n2.infraestrutura_real is not None
        mensagens = [{"role": "system", "content": PROMPT_N2_REAL if real else PROMPT_N2}]
    mensagens.append({"role": "user", "content": estado["relato"]})
    return {"rota": rota, "mensagens": mensagens, "proximo": "suporte_n1" if rota == "n1" else "investigacao_n2"}


def rotear(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    if estado["modo"] != "auto":
        return _iniciar_rota(estado, contexto, estado["modo"])
    contagem = reservar(estado, contexto, "rodadas", MAX_RODADAS_N2)
    if contagem is None:
        return {"resposta": "Limite de consultas ao modelo atingido.", "proximo": "responder"}
    try:
        resposta = _chamar_modelo(estado, contexto, messages=[
            {"role": "system", "content": "Classifique em n1 para suporte básico, consultas e registros de chamados; n2 para investigação aprofundada de infraestrutura; esclarecer para relato insuficiente. Retorne JSON."},
            {"role": "user", "content": estado["relato"]},
        ], stream=False, think=False, format=Rota.model_json_schema(), options={"temperature": 0})
        rota = Rota.model_validate_json(resposta.message.content or "").rota
    except (TimeoutError, RequestError, ConnectionError, ResponseError, ValueError) as erro:
        return {**contagem, "falhas": _falha(estado, _codigo_falha(erro)),
                "resposta": "Não foi possível selecionar o modo de atendimento. Informe o modo N1 ou N2.", "proximo": "responder"}
    if rota == "esclarecer" or rota == "n2" and contexto.n2 is None:
        mensagem = "Descreva o serviço e o problema para que eu possa ajudar." if rota == "esclarecer" else "Selecione uma infraestrutura real ou um cenário simulado para a investigação N2."
        return {**contagem, "resposta": mensagem, "proximo": "responder"}
    return {**contagem, **_iniciar_rota(estado, contexto, rota)}


def _pendencias(estado, mensagem, origem):
    limite = MAX_CHAMADAS_N1 if estado["rota"] == "n1" else MAX_CHAMADAS_N2
    disponiveis = max(0, limite - estado["chamadas_usadas"])
    chamadas = mensagem.tool_calls[:disponiveis]
    pendentes = [{"nome": c.function.name, "argumentos": dict(c.function.arguments), "origem": origem} for c in chamadas]
    serializada = mensagem_serializavel(mensagem.model_copy(update={"tool_calls": chamadas}))
    falhas = _falha(estado, "limite_chamadas") if len(chamadas) < len(mensagem.tool_calls) else estado["falhas"]
    return {"pendentes": pendentes, "mensagens": [*estado["mensagens"], serializada], "falhas": falhas,
            "proximo": "despachar" if pendentes else "validar_evidencias"}


def suporte_n1(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    limite = "A investigação atingiu o limite de cinco rodadas. Não foi possível concluir o diagnóstico. Recomendo acionar o suporte."
    contagem = reservar(estado, contexto, "rodadas", MAX_RODADAS)
    if contagem is None:
        return {"texto": limite, "texto_sistema": True, "proximo": "validar_evidencias"}
    texto_sistema = True
    try:
        resposta = _chamar_modelo(estado, contexto, messages=_mensagens_modelo(estado),
                                  tools=contexto.n1.esquemas_disponiveis(), stream=False)
    except (TimeoutError, TimeoutException):
        texto = "O Ollama demorou demais para responder. Tente novamente."
    except (ConnectionError, RequestError):
        texto = "Não consegui conectar ao Ollama. Verifique se ele está em execução."
    except ResponseError as erro:
        texto = f"O modelo {MODELO} não foi encontrado no Ollama." if erro.status_code == 404 else f"O Ollama retornou um erro: {erro.error}"
    except ValueError:
        texto = "O Ollama retornou uma resposta inválida. Tente novamente."
    else:
        mensagem = resposta.message
        if not mensagem.tool_calls:
            texto = (mensagem.content or "").strip() or "O modelo não apresentou uma resposta."
            texto_sistema = not bool((mensagem.content or "").strip())
        elif contagem["rodadas"] < MAX_RODADAS and estado["chamadas_usadas"] < MAX_CHAMADAS_N1:
            return {**contagem, **_pendencias(estado, mensagem, "modelo")}
        else:
            texto = limite if contagem["rodadas"] == MAX_RODADAS else "A investigação atingiu o limite de ferramentas. Recomendo acionar o suporte."
    return {**contagem, "texto": texto, "texto_sistema": texto_sistema, "proximo": "validar_evidencias"}


def investigacao_n2(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    if _restante(estado) <= 0:
        return {"falhas": _falha(estado, "limite_tempo"), "proximo": "sintese_n2"}
    contagem = reservar(estado, contexto, "rodadas", MAX_RODADAS_N2 - 1)
    if contagem is None:
        return {"proximo": "sintese_n2"}
    try:
        resposta = _chamar_modelo(estado, contexto, messages=_mensagens_modelo(estado),
                                  tools=contexto.n2.esquemas_disponiveis(), format=PlanoConsultas.model_json_schema(),
                                  stream=False, think=False, options={"temperature": 0, "num_predict": 500, "num_ctx": 4096})
    except (TimeoutError, TimeoutException, ConnectionError, RequestError, ResponseError, ValueError) as erro:
        return {**contagem, "falhas": _falha(estado, _codigo_falha(erro)), "proximo": "sintese_n2"}
    mensagem, origem, falhas = resposta.message, "modelo", estado["falhas"]
    if not mensagem.tool_calls and mensagem.content and mensagem.content.lstrip().startswith("{"):
        try:
            plano = PlanoConsultas.model_validate_json(mensagem.content)
            if plano.chamadas:
                mensagem = Message(role="assistant", content="", tool_calls=[
                    {"function": {"name": c.nome, "arguments": c.argumentos.model_dump()}} for c in plano.chamadas
                ])
                origem = "modelo_estruturado"
        except ValidationError:
            falhas = _falha(estado, "plano_estruturado_invalido")
    if mensagem.tool_calls:
        dados = _pendencias({**estado, "falhas": falhas}, mensagem.model_copy(update={"content": ""}), origem)
        return {**contagem, **dados}
    mensagens = list(estado["mensagens"])
    if getattr(resposta, "done_reason", None) == "length":
        mensagens.append({"role": "user", "content": "Use as ferramentas nativas agora ou responda FINALIZAR. /no_think"})
        return {**contagem, "mensagens": mensagens, "falhas": _falha(estado, "resposta_truncada"), "proximo": "investigacao_n2"}
    essenciais = {"consultar_status_servico", "consultar_logs", "consultar_metricas", "buscar_documentacao"}
    if not essenciais.issubset(c["ferramenta"] for c in estado["chamadas"]) and not estado["lembrete"]:
        mensagens.extend([mensagem_serializavel(mensagem), {"role": "user", "content": "Antes de concluir, avalie quais observações ainda faltam para sustentar o diagnóstico e consulte a documentação técnica."}])
        return {**contagem, "mensagens": mensagens, "falhas": falhas, "lembrete": True, "proximo": "investigacao_n2"}
    return {**contagem, "falhas": falhas, "proximo": "sintese_n2"}


def despachar(estado: EstadoGrafo):
    nome = estado["pendentes"][0]["nome"]
    if nome == "buscar_documentacao":
        return {"proximo": "recuperar_rag"}
    if nome in ESCRITAS and estado["rota"] == "n1":
        return {"proximo": "preparar_escrita"}
    return {"proximo": "executar_leitura"}


def _registrar_resultado(estado, contexto, resultado, duracao=0):
    chamada = estado["pendentes"][0]
    nome, argumentos, origem = chamada["nome"], chamada["argumentos"], chamada["origem"]
    if nome == "buscar_documentacao":
        resultado = filtrar_recuperacao(resultado)
    evidencias = resultado.get("evidencias", []) if resultado.get("ok") else []
    trechos = resultado.get("resultados", []) if nome == "buscar_documentacao" and resultado.get("ok") else []
    observacoes = {**estado["observacoes"], **{e["id"]: e for e in evidencias}}
    fontes = {**estado["fontes"], **{f["id"]: f for f in trechos}}
    alvos = set(estado["alvos"])
    if estado["rota"] == "n2" and origem.startswith("modelo"):
        infraestrutura = contexto.n2.infraestrutura
        if resultado.get("servico") in infraestrutura.servicos:
            alvos.add(resultado["servico"])
        if contexto.n2.infraestrutura_real and nome == "consultar_status_servico" and argumentos.get("servico") == "todos":
            alvos.update(e["servico"] for e in evidencias if e["tipo"] == "status")
        if resultado.get("codigo") == "servico_ambiguo":
            alvos.update(resultado.get("candidatos", []))
    chamadas = [*estado["chamadas"], {"ferramenta": nome, "argumentos": argumentos, "origem": origem,
               "servico_resolvido": resultado.get("servico"), "ok": bool(resultado.get("ok")),
               "codigo": resultado.get("codigo", "ok"), "duracao_ms": round(duracao, 2),
               "evidencias": [e["id"] for e in evidencias + trechos]}]
    mensagens, resultados, buscas = list(estado["mensagens"]), list(estado["resultados"]), list(estado["buscas_sem_evidencia"])
    if origem.startswith("modelo"):
        retorno = resultado
        if nome == "buscar_documentacao":
            retorno = {"ok": bool(trechos), "resultados": [{k: f[k] for k in ("id", "servico", "secao")} for f in trechos]}
        mensagens.append({"role": "tool", "tool_name": nome, "content": json.dumps(retorno, ensure_ascii=False)})
    if nome == "buscar_documentacao" and not trechos:
        buscas.append(resultado.get("erro") or "Nenhum trecho atingiu o limite de relevância.")
    elif nome != "buscar_documentacao":
        resultados.append((nome, resultado))
    if contexto.ao_executar_ferramenta:
        contexto.ao_executar_ferramenta(nome, argumentos, resultado)
    return {"observacoes": observacoes, "fontes": fontes, "alvos": sorted(alvos), "chamadas": chamadas,
            "mensagens": mensagens, "resultados": resultados, "buscas_sem_evidencia": buscas,
            "falhas": estado["falhas"] if resultado.get("ok") else [*estado["falhas"], f"ferramenta:{resultado.get('codigo', 'erro')}"],
            "pendentes": estado["pendentes"][1:], "operacao": None, "proximo": "validar_evidencias"}


def _limite_ferramentas(estado, codigo):
    mensagens = list(estado["mensagens"])
    if estado["rota"] == "n1":
        for chamada in estado["pendentes"]:
            mensagens.append({"role": "tool", "tool_name": chamada["nome"], "content": json.dumps({"ok": False, "codigo": codigo})})
    return {"falhas": _falha(estado, codigo), "pendentes": [], "mensagens": mensagens,
            "texto_sistema": True, "texto": "A investigação atingiu o limite de ferramentas. Recomendo acionar o suporte." if estado["rota"] == "n1" else None,
            "proximo": "validar_evidencias" if estado["rota"] == "n1" else "sintese_n2"}


def _reservar_ferramenta(estado, contexto):
    if _restante(estado) <= 0:
        return None, "limite_tempo"
    contagem = reservar(estado, contexto, "chamadas", MAX_CHAMADAS_N1 if estado["rota"] == "n1" else MAX_CHAMADAS_N2)
    return contagem, "limite_chamadas"


def _consultar(estado, contexto):
    contagem, codigo = _reservar_ferramenta(estado, contexto)
    if contagem is None:
        return _limite_ferramentas(estado, codigo)
    chamada = estado["pendentes"][0]
    executor = contexto.executor(estado["rota"])
    provedor, real = executor.provedor_embeddings, executor.infraestrutura_real
    anterior = provedor.prazo if isinstance(provedor, EmbeddingOllama) else None
    prazo_real = real.prazo if real else None
    inicio = perf_counter()
    try:
        if isinstance(provedor, EmbeddingOllama) and estado["rota"] == "n2":
            provedor.prazo = monotonic() + _restante(estado)
        if real:
            real.prazo = monotonic() + _restante(estado)
        resultado = executor.executar(chamada["nome"], chamada["argumentos"], estado["solicitacao_id"])
    finally:
        if isinstance(provedor, EmbeddingOllama):
            provedor.prazo = anterior
        if real:
            real.prazo = prazo_real
    return {**contagem, **_registrar_resultado(estado, contexto, resultado, (perf_counter() - inicio) * 1000)}


def executar_leitura(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    return _consultar(estado, runtime.context)


def recuperar_rag(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    return _consultar(estado, runtime.context)


def _erro_escrita(estado, contexto, erro, *, solicitada=False):
    resultado = resultado_erro(erro)
    chamada = estado["pendentes"][0]
    identificador = (estado.get("operacao") or {}).get("id") or chave_operacao(estado["thread_id"], estado["solicitacao_id"], chamada["nome"], chamada["argumentos"])
    try:
        encerrada = (resultado.get("codigo") == "sem_permissao" and bool(estado.get("operacao"))
                     and EscritasDuraveis(contexto.n1).recusar_autorizacao(identificador, estado["solicitacao_id"], estado["thread_id"], resultado))
        if not encerrada:
            if not solicitada:
                contexto.n1._registrar(estado["solicitacao_id"], identificador, chamada["nome"], "solicitada", chamada["argumentos"])
            contexto.n1._registrar(estado["solicitacao_id"], identificador, chamada["nome"], "recusada", chamada["argumentos"], resultado)
    except sqlite3.Error:
        resultado = {"ok": False, "codigo": "erro_auditoria", "erro": "Banco de auditoria indisponível. A operação foi interrompida."}
    return _registrar_resultado(estado, contexto, resultado)


def preparar_escrita(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    contagem, codigo = _reservar_ferramenta(estado, contexto)
    if contagem is None:
        return _limite_ferramentas(estado, codigo)
    chamada = estado["pendentes"][0]
    try:
        registro = EscritasDuraveis(contexto.n1).preparar(chamada["nome"], chamada["argumentos"], estado["solicitacao_id"], estado["thread_id"])
    except (ErroIncidente, sqlite3.Error) as erro:
        return {**contagem, **_erro_escrita(estado, contexto, erro)}
    if registro["resultado"] is not None:
        return {**contagem, **_registrar_resultado(estado, contexto, registro["resultado"])}
    operacao = {"id": registro["proposta"]["execucao_id"], "proposta": registro["proposta"]}
    return {**contagem, "operacao": operacao, "proximo": "executar_escrita" if registro["estado"] == "aprovada" else "aprovar"}


def aprovar(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    duraveis = EscritasDuraveis(contexto.n1)
    operacao = estado["operacao"]
    chave = (operacao["id"], estado["solicitacao_id"], estado["thread_id"])
    try:
        registro = duraveis.consultar(*chave)
    except (ErroIncidente, sqlite3.Error) as erro:
        return _erro_escrita(estado, contexto, erro, solicitada=True)
    if registro["estado"] == "pendente":
        # O LangGraph reexecuta este nó ao retomar. A decisão SQL anterior, se houver, prevalece.
        decisao = interrupt({"operacao_id": operacao["id"], "proposta": registro["proposta"]})
        if not isinstance(decisao, dict) or set(decisao) != {"operacao_id", "aprovado"} or decisao["operacao_id"] != operacao["id"] or type(decisao["aprovado"]) is not bool:
            return {"proximo": "aprovar"}
        try:
            registro = duraveis.decidir(*chave, decisao["aprovado"])
        except (ErroIncidente, sqlite3.Error) as erro:
            return _erro_escrita(estado, contexto, erro, solicitada=True)
    if registro["resultado"] is not None:
        return _registrar_resultado(estado, contexto, registro["resultado"])
    return {"proximo": "executar_escrita"}


def executar_escrita(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    try:
        resultado = EscritasDuraveis(contexto.n1).executar(estado["operacao"]["id"], estado["solicitacao_id"], estado["thread_id"])
    except (ErroIncidente, sqlite3.Error) as erro:
        return _erro_escrita(estado, contexto, erro, solicitada=True)
    return _registrar_resultado(estado, contexto, resultado)


def proxima_lacuna(estado, executor):
    observacoes, fontes, alvos = estado["observacoes"], estado["fontes"], set(estado["alvos"])
    real = executor.infraestrutura_real is not None
    estados = {e["servico"]: e["status"] for e in observacoes.values() if e["tipo"] == "status"}
    afetados = {servico for servico, status in estados.items() if status in {"instavel", "indisponivel"}}
    envolvidos = sorted(alvos | afetados)

    def consultou(nome, servico=None):
        return any(c["ferramenta"] == nome and (servico is None or c["servico_resolvido"] == servico or c["argumentos"].get("servico") == servico) for c in estado["chamadas"])

    if not envolvidos:
        return None
    if real and not consultou("consultar_dependencias", "erp"):
        return "consultar_dependencias", {"servico": "erp"}
    for servico in envolvidos:
        if servico not in estados and not consultou("consultar_status_servico", servico):
            return "consultar_status_servico", {"servico": servico}
        for ferramenta in ("consultar_logs", "consultar_metricas"):
            if not consultou(ferramenta, servico):
                return ferramenta, {"servico": servico}
    if not consultou("buscar_documentacao"):
        consulta = ("ERP: " if real else ", ".join(sorted(alvos or afetados)) + ": ") + estado["relato"]
        return "buscar_documentacao", {"consulta": consulta[:1200]}
    if real and not consultou("buscar_chamados_abertos", "erp"):
        return "buscar_chamados_abertos", {"servico": "erp"}
    conclusao = validar_diagnostico(estado["relato"], executor.infraestrutura.instante, observacoes, fontes, None, real=real)
    if conclusao.diagnostico["causa_raiz"]:
        return None
    for servico in envolvidos:
        if not consultou("consultar_dependencias", servico):
            return "consultar_dependencias", {"servico": servico}
    for servico in sorted(alvos or afetados):
        if not consultou("consultar_alteracoes_recentes", servico):
            return "consultar_alteracoes_recentes", {"servico": servico}
    if not consultou("buscar_incidentes_semelhantes"):
        return "buscar_incidentes_semelhantes", {"consulta": estado["relato"][:1200]}
    return None


def revalidacao_real(estado, executor):
    """Uma nova coleta por serviço e ferramenta quando a amostra envelheceu ou falhou."""
    if executor.infraestrutura_real is None:
        return None
    agora = datetime.fromisoformat(executor.infraestrutura.instante)
    ferramentas = {"status": "consultar_status_servico", "metrica": "consultar_metricas",
                   "log": "consultar_logs", "dependencia": "consultar_dependencias"}
    ultimas = {}
    for evidencia in estado["observacoes"].values():
        if evidencia["tipo"] in ferramentas:
            chave = (ferramentas[evidencia["tipo"]], evidencia["servico"])
            horario = datetime.fromisoformat(evidencia["horario"])
            ultimas[chave] = max(horario, ultimas.get(chave, horario))
    incompletas = {(nome, servico) for (nome, servico), horario in ultimas.items() if agora - horario > JANELA_ATUAL_REAL}
    for chamada in estado["chamadas"]:
        if chamada["ferramenta"] in ferramentas.values() and not chamada["ok"]:
            servico = chamada["servico_resolvido"] or chamada["argumentos"].get("servico")
            if servico in executor.infraestrutura.servicos and chamada["codigo"] in {"monitoramento_indisponivel", "monitoramento_invalido"}:
                incompletas.add((chamada["ferramenta"], servico))
    reconsultadas = {(c["ferramenta"], c["argumentos"].get("servico")) for c in estado["chamadas"] if c["origem"] == "revalidacao_evidencias"}
    for nome, servico in sorted(incompletas - reconsultadas):
        return {"nome": nome, "argumentos": {"servico": servico}, "origem": "revalidacao_evidencias"}
    return None


def _texto_n1(estado):
    """O resultado das mutações é apresentado a partir do retorno do backend."""
    escritas = [(nome, resultado) for nome, resultado in estado["resultados"] if nome in ESCRITAS]
    if not escritas:
        return estado["texto"]
    leituras = [(nome, resultado) for nome, resultado in estado["resultados"] if nome not in ESCRITAS]
    fatos = [_resumo_operacional(leituras)]
    for nome, resultado in escritas:
        if not resultado["ok"]:
            fatos.append("Operação não permitida." if resultado.get("codigo") == "sem_permissao" else resultado["erro"])
        elif nome == "criar_chamado":
            fatos.append(f"Chamado {resultado['chamado']['id']} criado.")
        else:
            fatos.append(f"Observação registrada no chamado {resultado['chamado_id']}.")
    return "\n".join(dict.fromkeys(fato for fato in fatos if fato))


def validar_evidencias(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    if estado["pendentes"]:
        return {"proximo": "despachar"}
    if estado["rota"] == "n1":
        if estado["texto"] is None:
            return {"proximo": "suporte_n1"}
        texto = _texto_n1(estado)
        resposta = _fundamentar_resposta(
            texto, estado["fontes"], estado["buscas_sem_evidencia"], estado["resultados"],
            relato=estado["relato"], texto_sistema=estado.get("texto_sistema", False) or
            any(nome in ESCRITAS for nome, _ in estado["resultados"]),
        )
        mensagens = [*estado["mensagens"], {"role": "assistant", "content": resposta}]
        return {"resposta": resposta, "historico": mensagens, "mensagens": mensagens, "proximo": "responder"}
    executor = contexto.n2
    if estado["sintetizado"]:
        proposta = PropostaDiagnostico.model_validate(estado["proposta"]) if estado["proposta"] is not None else None
        instante = executor.infraestrutura.instante
        validado = validar_diagnostico(estado["relato"], instante, estado["observacoes"],
                                        fontes_revisadas(estado["fontes"]), proposta, real=executor.infraestrutura_real is not None)
        falhas = list(estado["falhas"])
        if validado.referencias_invalidas:
            falhas.append("referencias_propostas_invalidas")
        if _restante(estado) <= 0 and "limite_tempo" not in falhas:
            falhas.append("limite_tempo")
        return {"diagnostico": validado.diagnostico, "instante_validacao": instante, "falhas": falhas,
                "resposta": formatar_diagnostico(validado.diagnostico), "proximo": "responder"}
    if _restante(estado) <= 0 or estado["chamadas_usadas"] >= MAX_CHAMADAS_N2:
        return {"falhas": _falha(estado, "limite_tempo" if _restante(estado) <= 0 else "limite_chamadas"), "proximo": "sintese_n2"}
    if not estado["alvos"] and not estado["observacoes"]:
        return {"proximo": "investigacao_n2"}
    lacuna = proxima_lacuna(estado, executor)
    if lacuna:
        nome, argumentos = lacuna
        return {"pendentes": [{"nome": nome, "argumentos": argumentos, "origem": "cobertura_evidencias"}], "proximo": "despachar"}
    if executor.infraestrutura_real:
        parcial = validar_diagnostico(estado["relato"], executor.infraestrutura.instante, estado["observacoes"], estado["fontes"], None, real=True)
        if not parcial.diagnostico["causa_raiz"] and (reconsulta := revalidacao_real(estado, executor)):
            return {"pendentes": [reconsulta], "proximo": "despachar"}
    return {"proximo": "sintese_n2"}


def sintese_n2(estado: EstadoGrafo, runtime: Runtime[ContextoGrafo]):
    contexto = runtime.context
    dados = {"sintetizado": True, "pendentes": [], "proximo": "validar_evidencias"}
    if _restante(estado) <= 0:
        return {**dados, "falhas": _falha(estado, "limite_tempo")}
    contagem = reservar(estado, contexto, "rodadas", MAX_RODADAS_N2)
    if contagem is None:
        return dados
    regras = REGRAS_REAIS if contexto.n2.infraestrutura_real else REGRAS
    sintese = [
        {"role": "system", "content": (
            "Proponha hipóteses e próximos passos no formato JSON fornecido. "
            "Use códigos de hipóteses do catálogo e IDs de observações STS, LOG, MET, DEP, ALT, CHA ou HIS realmente presentes. "
            "As referências da documentação ficam separadas. Não invente códigos ou identificadores. "
            "O backend classificará as hipóteses. Retorne listas vazias se faltar fundamento.\n"
            "Catálogo de causas: " + json.dumps({k: v.descricao for k, v in regras.items()}, ensure_ascii=False)
        )},
        {"role": "user", "content": json.dumps({"relato": estado["relato"], "observacoes": list(estado["observacoes"].values()),
            "documentacao": [{"id": f["id"], "secao": f["secao"], "texto": f["texto"]} for f in fontes_revisadas(estado["fontes"]).values()]}, ensure_ascii=False)},
    ]
    try:
        resposta = _chamar_modelo(estado, contexto, messages=sintese, stream=False, think=False,
                                  format=PropostaDiagnostico.model_json_schema(), options={"temperature": 0, "num_predict": 900, "num_ctx": 4096})
        proposta = PropostaDiagnostico.model_validate_json(resposta.message.content or "")
        dados["proposta"] = proposta.model_dump()
    except (TimeoutError, TimeoutException, ConnectionError, RequestError, ResponseError) as erro:
        dados["falhas"] = _falha(estado, _codigo_falha(erro))
    except (ValidationError, ValueError):
        dados["falhas"] = _falha(estado, "diagnostico_estruturado_invalido")
    return {**contagem, **dados}


def responder(estado: EstadoGrafo):
    return {"resposta": estado["resposta"]}


def construir_grafo(checkpointer):
    grafo = StateGraph(EstadoGrafo, context_schema=ContextoGrafo)
    nos = (rotear, suporte_n1, investigacao_n2, despachar, executar_leitura, recuperar_rag, preparar_escrita,
           aprovar, executar_escrita, validar_evidencias, sintese_n2, responder)
    for no in nos:
        grafo.add_node(no.__name__, no)
    grafo.add_edge(START, "rotear")
    caminhos = {
        "rotear": ["suporte_n1", "investigacao_n2", "responder"],
        "suporte_n1": ["despachar", "validar_evidencias"],
        "investigacao_n2": ["despachar", "investigacao_n2", "sintese_n2", "validar_evidencias"],
        "despachar": ["executar_leitura", "recuperar_rag", "preparar_escrita"],
        "executar_leitura": ["validar_evidencias", "sintese_n2"],
        "recuperar_rag": ["validar_evidencias", "sintese_n2"],
        "preparar_escrita": ["aprovar", "executar_escrita", "validar_evidencias"],
        "aprovar": ["aprovar", "executar_escrita", "validar_evidencias"],
        "executar_escrita": ["validar_evidencias"],
        "validar_evidencias": ["despachar", "suporte_n1", "investigacao_n2", "sintese_n2", "responder"],
        "sintese_n2": ["validar_evidencias"],
    }
    for origem, destinos in caminhos.items():
        grafo.add_conditional_edges(origem, lambda estado: estado["proximo"], {destino: destino for destino in destinos})
    grafo.add_edge("responder", END)
    return grafo.compile(checkpointer=checkpointer)
