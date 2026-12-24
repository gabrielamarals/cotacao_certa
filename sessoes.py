"""Sessões locais, checkpoints sincronizados e entrada/retomada autorizadas."""

import re
from pathlib import Path
from time import time
from uuid import uuid4

from filelock import FileLock, Timeout
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context

from database import agora_utc
from escritas import proposta_de_dados
from estado_grafo import ContextoGrafo, mensagem_serializavel
from grafo import LIMITE_GRAFO, construir_grafo


class ErroSessao(RuntimeError):
    pass


def _id_valido(thread_id):
    if not isinstance(thread_id, str) or not re.fullmatch(r"[0-9a-f]{32}", thread_id):
        raise ErroSessao("Identificador de sessão inválido.")


def consultar_thread(banco, usuario, thread_id):
    _id_valido(thread_id)
    with banco.transacao() as conexao:
        linha = conexao.execute("SELECT * FROM threads_grafo WHERE id=? AND usuario=?", (thread_id, usuario)).fetchone()
        if linha is None:
            raise ErroSessao("Sessão inexistente ou pertencente a outro usuário.")
        return dict(linha)


class SessaoGrafo:
    def __init__(self, contexto: ContextoGrafo, modo: str, *, thread_id=None):
        self.contexto = contexto
        self.banco = contexto.principal.banco
        self.usuario = contexto.principal.contexto.usuario
        self.modo = modo
        self.fonte = contexto.n2.infraestrutura.id if contexto.n2 else None
        if modo not in ("n1", "n2", "auto") or modo == "n2" and contexto.n2 is None or modo in ("n1", "auto") and contexto.n1 is None:
            raise ErroSessao("Modo ou fonte de infraestrutura inválida.")
        if contexto.n1 and contexto.n2 and (contexto.n1.contexto != contexto.n2.contexto or contexto.n1.banco.caminho.resolve() != contexto.n2.banco.caminho.resolve()):
            raise ErroSessao("As rotas precisam compartilhar a identidade e o banco da sessão.")
        if thread_id is None:
            self.thread_id = uuid4().hex
            with self.banco.transacao(escrita=True) as conexao:
                conexao.execute("INSERT INTO threads_grafo (id, usuario, modo, fonte, criado_em) VALUES (?, ?, ?, ?, ?)",
                                (self.thread_id, self.usuario, modo, self.fonte, agora_utc()))
        else:
            self.thread_id = thread_id
            linha = consultar_thread(self.banco, self.usuario, thread_id)
            if (linha["modo"], linha["fonte"]) != (modo, self.fonte):
                raise ErroSessao("O modo e a fonte de infraestrutura precisam corresponder à sessão original.")
        self.arquivo = Path(str(self.banco.caminho.resolve()) + ".checkpoints.db")
        self.lock = FileLock(str(self.arquivo) + f".{self.thread_id}.lock", timeout=0)
        self.config = {"configurable": {"thread_id": self.thread_id}, "recursion_limit": LIMITE_GRAFO}
        self._saver = None
        self.grafo = None

    def __enter__(self):
        self._saver = SqliteSaver.from_conn_string(str(self.arquivo))
        checkpointer = self._saver.__enter__()
        try:
            with tracing_context(enabled=False):
                self.grafo = construir_grafo(checkpointer)
        except BaseException:
            self._saver.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, tipo, erro, tb):
        self._saver.__exit__(tipo, erro, tb)

    def _verificar(self):
        consultar_thread(self.banco, self.usuario, self.thread_id)

    def _invoke(self, entrada):
        with tracing_context(enabled=False):
            resultado = self.grafo.invoke(entrada, self.config, context=self.contexto, durability="sync")
        return self._contadores_persistidos(resultado)

    def _contadores_persistidos(self, resultado):
        # Uma tentativa pode ter sido reservada antes de uma queda sem atualizar o checkpoint.
        if not resultado.get("solicitacao_id"):
            return resultado
        with self.banco.transacao() as conexao:
            linha = conexao.execute("SELECT rodadas, chamadas FROM solicitacoes_grafo WHERE id=? AND thread_id=?",
                                    (resultado["solicitacao_id"], self.thread_id)).fetchone()
        if linha is None:
            raise ErroSessao("Solicitação persistente não encontrada.")
        return {**resultado, "rodadas": linha["rodadas"], "chamadas_usadas": linha["chamadas"]}

    def estado(self):
        self._verificar()
        with tracing_context(enabled=False):
            return self.grafo.get_state(self.config)

    def pendencia(self):
        snapshot = self.estado()
        return snapshot.interrupts[0].value if snapshot.interrupts else None

    def nova_solicitacao(self, relato, *, historico=None, tempo_maximo=240):
        if not relato.strip() or tempo_maximo <= 0:
            raise ValueError("Informe um relato e um orçamento de tempo positivo.")
        try:
            with self.lock:
                snapshot = self.estado()
                if snapshot.next:
                    raise ErroSessao("Existe uma execução em andamento. Retome-a antes de enviar outra solicitação.")
                identificador = uuid4().hex
                with self.banco.transacao(escrita=True) as conexao:
                    conexao.execute("INSERT INTO solicitacoes_grafo (id, thread_id, criado_em) VALUES (?, ?, ?)",
                                    (identificador, self.thread_id, agora_utc()))
                inicio = time()
                mensagens = snapshot.values.get("historico", []) if historico is None else historico
                entrada = {"thread_id": self.thread_id, "solicitacao_id": identificador, "modo": self.modo,
                           "rota": "n1", "relato": relato, "inicio": inicio, "prazo": inicio + tempo_maximo,
                           "historico": [mensagem_serializavel(m) for m in mensagens], "mensagens": [], "pendentes": [],
                           "observacoes": {}, "fontes": {}, "alvos": [], "resultados": [], "buscas_sem_evidencia": [],
                           "chamadas": [], "falhas": [], "rodadas": 0, "chamadas_usadas": 0, "lembrete": False,
                           "sintetizado": False, "proposta": None, "operacao": None, "texto": None, "texto_sistema": False, "diagnostico": None, "instante_validacao": "",
                           "resposta": "", "proximo": "rotear"}
                return self._invoke(entrada)
        except Timeout as erro:
            raise ErroSessao("A sessão está em execução em outro processo.") from erro

    def retomar(self, operacao_id, aprovado):
        if type(aprovado) is not bool:
            raise ErroSessao("Aprovação precisa ser explicitamente verdadeira ou falsa.")
        try:
            with self.lock:
                pendencia = self.pendencia()
                if pendencia is None or pendencia["operacao_id"] != operacao_id:
                    raise ErroSessao("A aprovação não corresponde à operação pendente desta sessão.")
                return self._invoke(Command(resume={"operacao_id": operacao_id, "aprovado": aprovado}))
        except Timeout as erro:
            raise ErroSessao("A sessão está em execução em outro processo.") from erro

    def continuar(self):
        """Reexecuta o nó interrompido por falha; aprovação exige retomar()."""
        try:
            with self.lock:
                snapshot = self.estado()
                if snapshot.interrupts:
                    return self._contadores_persistidos({**snapshot.values, "__interrupt__": snapshot.interrupts})
                if snapshot.next:
                    return self._invoke(None)
                return self._contadores_persistidos(snapshot.values)
        except Timeout as erro:
            raise ErroSessao("A sessão está em execução em outro processo.") from erro

    def executar_com_confirmacao(self, relato, confirmar=None, **kwargs):
        """Adaptador para a API síncrona anterior, com a mesma decisão explícita."""
        resultado = self.nova_solicitacao(relato, **kwargs)
        while pendencia := self.pendencia():
            try:
                aprovado = confirmar is not None and confirmar(proposta_de_dados(pendencia["proposta"])) is True
            except (KeyboardInterrupt, Exception):
                aprovado = False
            resultado = self.retomar(pendencia["operacao_id"], aprovado)
        return resultado
