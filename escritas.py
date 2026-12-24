"""Propostas, decisões e efeitos de escrita duráveis no SQLite operacional."""

import hashlib
import json
import sqlite3
from dataclasses import asdict

import incidentes
from autorizacao import ContextoUsuario, PropostaEscrita
from database import agora_utc
from incidentes import ChamadoRelacionado, ErroIncidente, Preparacao


def _json(objeto):
    return json.dumps(objeto, ensure_ascii=False, sort_keys=True)


def chave_operacao(thread_id, solicitacao_id, nome, argumentos):
    """A mesma proposta da mesma solicitação conserva sua identidade após replay."""
    dados = _json([thread_id, solicitacao_id, nome, argumentos])
    return hashlib.sha256(dados.encode("utf-8")).hexdigest()


def proposta_de_dados(dados: dict) -> PropostaEscrita:
    preparacao = dados["preparacao"]
    return PropostaEscrita(
        dados["execucao_id"], dados["solicitacao_id"], ContextoUsuario(**dados["contexto"]), dados["ferramenta"],
        Preparacao(tuple(tuple(item) for item in preparacao["argumentos"]),
                   tuple(ChamadoRelacionado(**item) for item in preparacao["relacionados"])),
    )


def resultado_erro(erro: Exception) -> dict:
    if isinstance(erro, ErroIncidente):
        return erro.resultado
    if isinstance(erro, sqlite3.IntegrityError):
        return {"ok": False, "codigo": "conflito_integridade", "erro": "Conflito com os dados do banco. Consulte os chamados novamente."}
    return {"ok": False, "codigo": "erro_banco", "erro": "Não foi possível concluir a operação no banco de dados."}


class EscritasDuraveis:
    def __init__(self, executor):
        self.executor = executor
        self.banco = executor.banco

    def _linha(self, conexao, operacao_id, solicitacao_id, thread_id):
        linha = conexao.execute("SELECT * FROM operacoes_escrita WHERE id = ?", (operacao_id,)).fetchone()
        if (linha is None or linha["solicitacao_id"] != solicitacao_id or linha["thread_id"] != thread_id
                or linha["usuario"] != self.executor.contexto.usuario
                or linha["perfil"] != self.executor.contexto.perfil
                or self.executor.infraestrutura is not None or not self.executor.contexto.permite("escrita")):
            raise ErroIncidente("sem_permissao", "A operação não pertence a esta sessão ou a autorização mudou.")
        if thread_id is not None:
            vinculo = conexao.execute(
                "SELECT t.usuario FROM solicitacoes_grafo s JOIN threads_grafo t ON t.id=s.thread_id WHERE s.id=? AND t.id=?",
                (solicitacao_id, thread_id),
            ).fetchone()
            if vinculo is None or vinculo["usuario"] != self.executor.contexto.usuario:
                raise ErroIncidente("sem_permissao", "Solicitação não pertence à sessão atual.")
        return linha

    def _resposta(self, linha):
        return {"estado": linha["estado"], "proposta": json.loads(linha["preparacao"]),
                "resultado": json.loads(linha["resultado"]) if linha["resultado"] else None}

    def preparar(self, nome, argumentos, solicitacao_id, thread_id=None, *, execucao_id=None, solicitada=False):
        ferramenta, dados = self.executor._validar(nome, argumentos)
        if ferramenta.permissao != "escrita":
            raise ErroIncidente("argumentos_invalidos", "A ferramenta não é uma operação de escrita.")
        with self.banco.transacao(escrita=True) as conexao:
            dados = incidentes.normalizar_criacao(conexao, **dados) if nome == "criar_chamado" else incidentes.normalizar_observacao(**dados)
            identificador = execucao_id or chave_operacao(thread_id, solicitacao_id, nome, dados)
            if conexao.execute("SELECT 1 FROM operacoes_escrita WHERE id=?", (identificador,)).fetchone():
                linha = self._linha(conexao, identificador, solicitacao_id, thread_id)
                if linha["ferramenta"] != nome or linha["argumentos"] != _json(dados):
                    raise ErroIncidente("operacao_incompativel", "O identificador já está associado a outra proposta.")
                return self._resposta(linha)
            if thread_id is not None:
                vinculo = conexao.execute(
                    "SELECT t.usuario FROM solicitacoes_grafo s JOIN threads_grafo t ON t.id=s.thread_id WHERE s.id=? AND t.id=?",
                    (solicitacao_id, thread_id),
                ).fetchone()
                if vinculo is None or vinculo["usuario"] != self.executor.contexto.usuario:
                    raise ErroIncidente("sem_permissao", "Solicitação não pertence à sessão atual.")
            preparacao = self.executor._preparar(conexao, nome, dados, solicitacao_id)
            normalizados = dict(preparacao.argumentos)
            # Mesmo uma variante da proposta não pode contornar a recusa anterior.
            from tools import _argumentos_auditaveis
            cancelada = conexao.execute(
                "SELECT 1 FROM auditoria WHERE solicitacao_id=? AND usuario=? AND ferramenta=? AND evento='cancelada' AND argumentos=?",
                (solicitacao_id, self.executor.contexto.usuario, nome, _argumentos_auditaveis(normalizados)),
            ).fetchone()
            if cancelada:
                raise ErroIncidente("cancelado", "Esta operação já foi recusada nesta solicitação.")
            proposta = PropostaEscrita(identificador, solicitacao_id, self.executor.contexto, nome, preparacao)
            conexao.execute(
                """INSERT INTO operacoes_escrita (id, solicitacao_id, thread_id, usuario, perfil, ferramenta,
                   argumentos, preparacao, estado, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pendente', ?)""",
                (identificador, solicitacao_id, thread_id, proposta.contexto.usuario, proposta.contexto.perfil,
                 nome, _json(dados), _json(asdict(proposta)), agora_utc()),
            )
            if not solicitada:
                self.executor._auditar(conexao, solicitacao_id, identificador, nome, "solicitada", dados)
            self.executor._auditar(conexao, solicitacao_id, identificador, nome, "proposta", normalizados)
            return self._resposta(self._linha(conexao, identificador, solicitacao_id, thread_id))

    def consultar(self, operacao_id, solicitacao_id, thread_id):
        with self.banco.transacao() as conexao:
            return self._resposta(self._linha(conexao, operacao_id, solicitacao_id, thread_id))

    def recusar_autorizacao(self, operacao_id, solicitacao_id, thread_id, resultado):
        """Encerra a proposta do próprio usuário quando a autorização foi revogada."""
        with self.banco.transacao(escrita=True) as conexao:
            linha = conexao.execute(
                """SELECT o.* FROM operacoes_escrita o JOIN solicitacoes_grafo s ON s.id=o.solicitacao_id
                   JOIN threads_grafo t ON t.id=s.thread_id
                   WHERE o.id=? AND s.id=? AND t.id=? AND o.thread_id=t.id AND o.usuario=? AND t.usuario=o.usuario""",
                (operacao_id, solicitacao_id, thread_id, self.executor.contexto.usuario),
            ).fetchone()
            if linha is None or linha["estado"] not in ("pendente", "aprovada"):
                return False
            proposta = proposta_de_dados(json.loads(linha["preparacao"]))
            self.executor._auditar(conexao, solicitacao_id, operacao_id, proposta.ferramenta, "recusada",
                                   dict(proposta.preparacao.argumentos), resultado)
            conexao.execute("UPDATE operacoes_escrita SET estado='recusada', resultado=? WHERE id=?",
                            (_json(resultado), operacao_id))
            return True

    def decidir(self, operacao_id, solicitacao_id, thread_id, aprovado):
        if type(aprovado) is not bool:
            raise ErroIncidente("confirmacao_invalida", "A decisão precisa ser explicitamente booleana.")
        with self.banco.transacao(escrita=True) as conexao:
            linha = self._linha(conexao, operacao_id, solicitacao_id, thread_id)
            if linha["estado"] != "pendente":
                if (linha["estado"] == "cancelada") == aprovado:
                    raise ErroIncidente("decisao_conflitante", "A proposta já recebeu outra decisão.")
                return self._resposta(linha)
            proposta = proposta_de_dados(json.loads(linha["preparacao"]))
            resultado = None if aprovado else {"ok": False, "codigo": "cancelado", "erro": "Operação cancelada pelo usuário."}
            conexao.execute("UPDATE operacoes_escrita SET estado=?, resultado=? WHERE id=?",
                            ("aprovada" if aprovado else "cancelada", _json(resultado) if resultado else None, operacao_id))
            self.executor._auditar(conexao, solicitacao_id, operacao_id, proposta.ferramenta,
                                   "confirmada" if aprovado else "cancelada", dict(proposta.preparacao.argumentos), resultado)
            return self._resposta(self._linha(conexao, operacao_id, solicitacao_id, thread_id))

    def executar(self, operacao_id, solicitacao_id, thread_id):
        """Efeito, retorno e auditoria de sucesso são uma única transação."""
        try:
            with self.banco.transacao(escrita=True) as conexao:
                linha = self._linha(conexao, operacao_id, solicitacao_id, thread_id)
                if linha["resultado"] is not None:
                    return json.loads(linha["resultado"])
                if linha["estado"] != "aprovada":
                    raise ErroIncidente("confirmacao_pendente", "A operação ainda aguarda aprovação humana.")
                proposta = proposta_de_dados(json.loads(linha["preparacao"]))
                dados = dict(proposta.preparacao.argumentos)
                atual = self.executor._preparar(conexao, proposta.ferramenta, dados, solicitacao_id)
                if atual != proposta.preparacao:
                    raise ErroIncidente("proposta_desatualizada", "Os dados mudaram durante a confirmação. Avalie a nova situação.")
                if proposta.ferramenta == "criar_chamado":
                    resultado = incidentes.inserir_chamado(conexao, atual, proposta.contexto.usuario)
                else:
                    resultado = incidentes.inserir_observacao(conexao, atual, proposta.contexto.usuario, solicitacao_id)
                self.executor._auditar(conexao, solicitacao_id, operacao_id, proposta.ferramenta, "sucesso", dados, resultado)
                conexao.execute("UPDATE operacoes_escrita SET estado='concluida', resultado=? WHERE id=?",
                                (_json(resultado), operacao_id))
                return resultado
        except (ErroIncidente, sqlite3.Error) as erro:
            # O efeito anterior foi revertido. Só uma operação aprovada pode passar para recusada.
            with self.banco.transacao(escrita=True) as conexao:
                linha = self._linha(conexao, operacao_id, solicitacao_id, thread_id)
                if linha["resultado"] is not None:
                    return json.loads(linha["resultado"])
                if linha["estado"] != "aprovada":
                    raise erro
                proposta = proposta_de_dados(json.loads(linha["preparacao"]))
                resultado = resultado_erro(erro)
                self.executor._auditar(conexao, solicitacao_id, operacao_id, proposta.ferramenta, "recusada",
                                       dict(proposta.preparacao.argumentos), resultado)
                conexao.execute("UPDATE operacoes_escrita SET estado='recusada', resultado=? WHERE id=?",
                                (_json(resultado), operacao_id))
                return resultado
