"""Registro de ferramentas Ollama e execução controlada pelo backend."""

import hashlib
import json
import sqlite3
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import uuid4
from time import perf_counter

import incidentes
import rag
from autorizacao import ContextoUsuario, PropostaEscrita
from database import BancoDados, agora_utc
from embeddings import EmbeddingOllama, ProvedorEmbeddings
from incidentes import ErroIncidente, Preparacao
from infraestrutura_real import InfraestruturaReal
from simulador import InfraestruturaSimulada


@dataclass(frozen=True)
class Campo:
    descricao: str
    limite: int


CAMPOS = {
    "servico": Campo("Serviço: vpn, email, erp, internet ou nome alternativo.", 100),
    "id_chamado": Campo("Identificador existente, por exemplo CH-1001.", 24),
    "prioridade": Campo("Prioridade: baixa, media ou alta.", 20),
    "resumo": Campo("Descrição do problema relatado.", 500),
    "tipo": Campo("Tipo: " + ", ".join(incidentes.TIPOS_INCIDENTE) + ".", 30),
    "escopo": Campo(
        "Impacto: geral, setor:<nome>, individual ou individual:<identificador>.", 100
    ),
    "texto": Campo("Observação a registrar no chamado.", 2000),
    "consulta": Campo("Descreva o serviço e os sintomas para encontrar procedimentos técnicos.", 1200),
}


@dataclass(frozen=True)
class Ferramenta:
    descricao: str
    campos: tuple[str, ...]
    consulta: Callable[..., dict] | None = None

    @property
    def permissao(self) -> str:
        return "leitura" if self.consulta is not None else "escrita"


FERRAMENTAS = {
    "consultar_status_servico": Ferramenta(
        "Consulta o status e os detalhes de um serviço corporativo.",
        ("servico",), incidentes.consultar_status_servico,
    ),
    "buscar_chamados_abertos": Ferramenta(
        "Busca chamados abertos ou em atendimento de um serviço.",
        ("servico",), incidentes.buscar_chamados_abertos,
    ),
    "consultar_chamado": Ferramenta(
        "Consulta um chamado específico e suas observações.",
        ("id_chamado",), incidentes.consultar_chamado,
    ),
    "buscar_documentacao": Ferramenta(
        "Recupera trechos relevantes dos manuais técnicos e referências para fundamentar orientações.",
        ("consulta",), rag.buscar_documentacao,
    ),
    "criar_chamado": Ferramenta(
        "Propõe a abertura de um chamado distinto. O backend exige confirmação humana.",
        ("servico", "prioridade", "resumo", "tipo", "escopo"),
    ),
    "adicionar_observacao": Ferramenta(
        "Propõe registrar uma observação em um chamado existente com confirmação humana.",
        ("id_chamado", "texto"),
    ),
}


# No laboratório, as operações de infraestrutura e incidentes são somente de leitura.
FERRAMENTAS_N2 = {
    nome: ferramenta for nome, ferramenta in FERRAMENTAS.items() if ferramenta.permissao == "leitura"
}
FERRAMENTAS_N2.update({
    "consultar_logs": Ferramenta("Consulta logs simulados do serviço, com horário e código de evento.", ("servico",), InfraestruturaSimulada.consultar_logs),
    "consultar_metricas": Ferramenta("Consulta as métricas simuladas do serviço, com horário e unidade.", ("servico",), InfraestruturaSimulada.consultar_metricas),
    "consultar_dependencias": Ferramenta("Consulta dependências diretas e o estado observado dos componentes.", ("servico",), InfraestruturaSimulada.consultar_dependencias),
    "consultar_alteracoes_recentes": Ferramenta("Consulta o histórico de alterações do serviço.", ("servico",), InfraestruturaSimulada.consultar_alteracoes_recentes),
    "buscar_incidentes_semelhantes": Ferramenta("Busca ocorrências históricas semelhantes. Histórico não confirma a causa atual.", ("consulta",), InfraestruturaSimulada.buscar_incidentes_semelhantes),
})
FERRAMENTAS_REAIS = {
    **FERRAMENTAS_N2,
    "consultar_logs": Ferramenta("Consulta logs recentes reais do ERP e de operações no PostgreSQL.", ("servico",), InfraestruturaReal.consultar_logs),
    "consultar_metricas": Ferramenta("Consulta métricas atuais do Prometheus e sondas independentes.", ("servico",), InfraestruturaReal.consultar_metricas),
    "consultar_alteracoes_recentes": Ferramenta("Verifica a disponibilidade do histórico de alterações.", ("servico",), InfraestruturaReal.consultar_alteracoes_recentes),
    "buscar_incidentes_semelhantes": Ferramenta("Verifica se há histórico de incidentes reais monitorados.", ("consulta",), InfraestruturaReal.buscar_incidentes_semelhantes),
}
FERRAMENTAS_CHAMADOS = {"buscar_chamados_abertos", "consultar_chamado"}


def _argumentos_auditaveis(argumentos: object) -> str:
    """Registra campos e hashes dos textos livres, evitando duplicar seu conteúdo."""
    if not isinstance(argumentos, Mapping):
        return json.dumps({"tipo_invalido": type(argumentos).__name__})
    seguros = {}
    for campo, valor in argumentos.items():
        if campo not in CAMPOS:
            seguros[str(campo)[:80]] = "<campo inesperado>"
        elif not isinstance(valor, str):
            seguros[campo] = f"<{type(valor).__name__}>"
        elif campo in {"resumo", "texto", "consulta"}:
            seguros[campo] = {
                "tamanho": len(valor),
                "sha256": hashlib.sha256(valor.encode("utf-8", errors="replace")).hexdigest(),
            }
        else:
            seguros[campo] = valor[:100]
    return json.dumps(seguros, sort_keys=True)


class ExecutorFerramentas:
    """Fronteira entre as sugestões do modelo e as operações do sistema."""

    def __init__(
        self,
        banco: BancoDados | None = None,
        contexto: ContextoUsuario | None = None,
        confirmar: Callable[[PropostaEscrita], bool] | None = None,
        *,
        provedor_embeddings: ProvedorEmbeddings | None = None,
        simulador: InfraestruturaSimulada | None = None,
        infraestrutura_real: InfraestruturaReal | None = None,
    ):
        if simulador is not None and infraestrutura_real is not None:
            raise ValueError("Selecione somente uma fonte de infraestrutura.")
        self.banco = banco if banco is not None else BancoDados()
        self.banco.inicializar()
        self.contexto = contexto if contexto is not None else ContextoUsuario("local", "consulta")
        self.confirmar = confirmar
        self.simulador = simulador
        self.infraestrutura_real = infraestrutura_real
        self.infraestrutura = infraestrutura_real or simulador
        self.ferramentas = FERRAMENTAS_REAIS if infraestrutura_real else FERRAMENTAS_N2 if simulador else FERRAMENTAS
        self.provedor_embeddings = provedor_embeddings if provedor_embeddings is not None else EmbeddingOllama()

    def esquemas_disponiveis(self) -> list[dict]:
        """Descrições enviadas ao modelo no formato nativo de tool calling."""
        return [
            {
                "type": "function",
                "function": {
                    "name": nome,
                    "description": ferramenta.descricao,
                    "parameters": {
                        "type": "object",
                        "properties": {
                            campo: {"type": "string", "description": (
                                "Serviço disponível no laboratório: " + ", ".join(self.infraestrutura.servicos)
                                + ". Para consultar status de todos, use todos."
                                if campo == "servico" and self.infraestrutura else CAMPOS[campo].descricao
                            )}
                            for campo in ferramenta.campos
                        },
                        "required": list(ferramenta.campos),
                        "additionalProperties": False,
                    },
                },
            }
            for nome, ferramenta in self.ferramentas.items()
            if self.contexto.permite(ferramenta.permissao)
        ]

    def _validar(self, nome: str, argumentos: object) -> tuple[Ferramenta, dict]:
        if isinstance(nome, str) and self.infraestrutura and nome in FERRAMENTAS and nome not in self.ferramentas:
            raise ErroIncidente("sem_permissao", "A investigação N2 permite somente consultas.")
        if not isinstance(nome, str) or nome not in self.ferramentas:
            raise ErroIncidente("ferramenta_desconhecida", f"Ferramenta desconhecida: {nome}.")

        ferramenta = self.ferramentas[nome]
        if not self.contexto.permite(ferramenta.permissao):
            raise ErroIncidente("sem_permissao", "Seu perfil não tem permissão para esta operação.")

        if not isinstance(argumentos, Mapping) or set(argumentos) != set(ferramenta.campos):
            raise ErroIncidente(
                "argumentos_invalidos",
                f"A ferramenta exige exatamente os argumentos: {', '.join(ferramenta.campos)}.",
            )

        dados = {}
        for campo in ferramenta.campos:
            valor = argumentos[campo]
            if not isinstance(valor, str) or not valor.strip() or len(valor) > CAMPOS[campo].limite:
                raise ErroIncidente(
                    "argumentos_invalidos",
                    f"O campo '{campo}' deve ser um texto não vazio de até {CAMPOS[campo].limite} caracteres.",
                )
            if any(
                unicodedata.category(caractere) in {"Cc", "Cf", "Cs"}
                and (campo not in {"resumo", "texto"} or caractere not in "\n\t")
                for caractere in valor
            ):
                raise ErroIncidente("argumentos_invalidos", f"Campo {campo} contém caracteres inválidos.")
            dados[campo] = valor.strip()
        return ferramenta, dados

    def _auditar(
        self, conexao: sqlite3.Connection, solicitacao_id: str, execucao_id: str,
        nome: str, evento: str, argumentos: object, resultado: dict | None = None,
        duracao_ms: float | None = None,
    ) -> None:
        dados = resultado or {}
        chamado_id = dados.get("chamado_id") or dados.get("chamado", {}).get("id")
        referencias = None
        if nome == "buscar_documentacao" and resultado is not None:
            referencias = json.dumps([trecho["id"] for trecho in dados.get("resultados", [])])
        elif self.infraestrutura and resultado is not None:
            referencias = json.dumps([evidencia["id"] for evidencia in dados.get("evidencias", [])])
        conexao.execute(
            """
            INSERT INTO auditoria (
                momento, solicitacao_id, execucao_id, usuario, perfil, ferramenta,
                evento, argumentos, codigo_resultado, chamado_id, referencias, cenario, duracao_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                agora_utc(), solicitacao_id, execucao_id, self.contexto.usuario,
                self.contexto.perfil, str(nome)[:100], evento,
                _argumentos_auditaveis(argumentos),
                dados.get("codigo", "ok") if resultado is not None else None,
                chamado_id, referencias, self.infraestrutura.id if self.infraestrutura else None, duracao_ms,
            ),
        )

    def _registrar(self, *args, **kwargs) -> None:
        with self.banco.transacao(escrita=True) as conexao:
            self._auditar(conexao, *args, **kwargs)

    def _preparar(
        self, conexao: sqlite3.Connection, nome: str, dados: dict, solicitacao_id: str,
    ) -> Preparacao:
        if nome == "criar_chamado":
            return incidentes.preparar_criacao(conexao, **dados)
        return incidentes.preparar_observacao(conexao, **dados, solicitacao_id=solicitacao_id)

    def _escrever(
        self, nome: str, dados: dict, solicitacao_id: str, execucao_id: str,
    ) -> dict:
        # A preparação é somente leitura. Nenhuma transação fica aberta durante a confirmação.
        with self.banco.transacao() as conexao:
            preparacao = self._preparar(conexao, nome, dados, solicitacao_id)
            dados = dict(preparacao.argumentos)
            cancelamento = conexao.execute(
                """
                SELECT id FROM auditoria WHERE solicitacao_id = ? AND usuario = ?
                AND ferramenta = ? AND evento = 'cancelada' AND argumentos = ?
                """,
                (solicitacao_id, self.contexto.usuario, nome, _argumentos_auditaveis(dados)),
            ).fetchone()

        if cancelamento:
            raise ErroIncidente("cancelado", "Esta operação já foi recusada nesta solicitação.")

        proposta = PropostaEscrita(execucao_id, solicitacao_id, self.contexto, nome, preparacao)
        self._registrar(solicitacao_id, execucao_id, nome, "proposta", dados)

        try:
            aprovado = self.confirmar is not None and self.confirmar(proposta) is True
        except (EOFError, KeyboardInterrupt):
            aprovado = False
        except Exception as erro:
            raise ErroIncidente("falha_confirmacao", "Não foi possível obter a confirmação.") from erro

        if not aprovado:
            resultado = {
                "ok": False, "codigo": "cancelado", "erro": "Operação cancelada pelo usuário."
            }
            self._registrar(solicitacao_id, execucao_id, nome, "cancelada", dados, resultado)
            return resultado

        self._registrar(solicitacao_id, execucao_id, nome, "confirmada", dados)

        # Revalida o estado após a aprovação. Outra sessão pode ter criado um incidente.
        with self.banco.transacao(escrita=True) as conexao:
            if self.contexto != proposta.contexto or not self.contexto.permite("escrita"):
                raise ErroIncidente("sem_permissao", "A autorização mudou. Operação recusada.")
            atual = self._preparar(conexao, nome, dados, solicitacao_id)
            if atual != preparacao:
                raise ErroIncidente(
                    "proposta_desatualizada",
                    "Os dados mudaram durante a confirmação. Avalie a nova situação.",
                )

            if nome == "criar_chamado":
                resultado = incidentes.inserir_chamado(conexao, atual, self.contexto.usuario)
            else:
                resultado = incidentes.inserir_observacao(
                    conexao, atual, self.contexto.usuario, solicitacao_id,
                )

            # A escrita e o registro de sucesso são confirmados juntos.
            self._auditar(conexao, solicitacao_id, execucao_id, nome, "sucesso", dados, resultado)
        return resultado

    def executar(self, nome: str, argumentos: object, solicitacao_id: str | None = None) -> dict:
        solicitacao_id = solicitacao_id or uuid4().hex
        execucao_id = uuid4().hex
        inicio = perf_counter()
        dados = argumentos
        try:
            self._registrar(solicitacao_id, execucao_id, nome, "solicitada", dados)
            ferramenta, dados = self._validar(nome, argumentos)
            if ferramenta.consulta is None:
                return self._escrever(nome, dados, solicitacao_id, execucao_id)

            if nome == "buscar_documentacao":
                # A inferência de embeddings ocorre sem manter uma transação de escrita aberta.
                resultado = rag.buscar_documentacao(self.banco, self.provedor_embeddings, **dados)
                evento = "sucesso" if resultado["ok"] else "recusada"
                self._registrar(solicitacao_id, execucao_id, nome, evento, dados, resultado,
                                duracao_ms=(perf_counter() - inicio) * 1000)
                return resultado

            if self.infraestrutura and (not self.infraestrutura_real or nome not in FERRAMENTAS_CHAMADOS):
                resultado = getattr(self.infraestrutura, nome)(**dados)
                self._registrar(
                    solicitacao_id, execucao_id, nome, "sucesso", dados, resultado,
                    duracao_ms=(perf_counter() - inicio) * 1000,
                )
                return resultado

            with self.banco.transacao(escrita=True) as conexao:
                if self.infraestrutura_real and nome == "buscar_chamados_abertos":
                    try:
                        dados["servico"] = self.infraestrutura_real.resolver_servico(dados["servico"])
                    except ErroIncidente:
                        pass  # Os chamados de outros serviços continuam disponíveis no SQLite.
                if self.infraestrutura_real and nome == "buscar_chamados_abertos" and dados["servico"] == "banco_erp":
                    resultado = {"ok": True, "servico": "banco_erp", "chamados": []}
                else:
                    resultado = ferramenta.consulta(conexao, **dados)
                if self.infraestrutura_real and nome in FERRAMENTAS_CHAMADOS:
                    chamados = resultado.get("chamados", [resultado["chamado"]] if "chamado" in resultado else [])
                    resultado["evidencias"] = [
                        {"id": "CHA-" + chamado["id"], "tipo": "chamado", "servico": chamado["servico"],
                         "mensagem": f"{chamado['id']} ({chamado['status']}): {chamado['resumo']}",
                         "fonte": "sqlite-chamados", "id_chamado": chamado["id"]}
                        for chamado in chamados
                    ]
                    resultado["mensagem"] = "Chamados do cadastro local. São contexto de atendimento, não telemetria atual."
                self._auditar(conexao, solicitacao_id, execucao_id, nome, "sucesso", dados, resultado,
                              duracao_ms=(perf_counter() - inicio) * 1000)
            return resultado

        except ErroIncidente as erro:
            resultado = erro.resultado
        except sqlite3.IntegrityError:
            resultado = {
                "ok": False, "codigo": "conflito_integridade",
                "erro": "Conflito com os dados do banco. Consulte os chamados novamente.",
            }
        except sqlite3.Error:
            resultado = {
                "ok": False, "codigo": "erro_banco",
                "erro": "Não foi possível concluir a operação no banco de dados.",
            }

        # Erros, recusas de permissão e duplicidades também são auditados.
        try:
            self._registrar(
                solicitacao_id, execucao_id, nome, "recusada", dados, resultado,
                duracao_ms=(perf_counter() - inicio) * 1000,
            )
        except sqlite3.Error:
            return {
                "ok": False, "codigo": "erro_auditoria",
                "erro": "Banco de auditoria indisponível. A operação foi interrompida.",
            }
        return resultado


# As funções de leitura da versão 0.1 continuam disponíveis para chamadas Python.
def consultar_status_servico(servico: str) -> dict:
    return executar_ferramenta("consultar_status_servico", {"servico": servico})


def buscar_chamados_abertos(servico: str) -> dict:
    return executar_ferramenta("buscar_chamados_abertos", {"servico": servico})


def executar_ferramenta(nome: str, argumentos: object) -> dict:
    return ExecutorFerramentas().executar(nome, argumentos)
