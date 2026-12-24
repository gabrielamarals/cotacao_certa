"""Consultas e regras de negócio dos incidentes registrados no SQLite."""

import re
import sqlite3
from dataclasses import dataclass

from database import agora_utc
from normalizacao import normalizar_texto

PRIORIDADES = ("baixa", "media", "alta")
TIPOS_INCIDENTE = (
    "falha_acesso", "intermitencia", "indisponibilidade", "configuracao",
    "desempenho", "erro_aplicacao", "outro",
)


class ErroIncidente(Exception):
    """Regra de negócio que impede a execução de uma operação."""

    def __init__(self, codigo: str, mensagem: str, **detalhes):
        super().__init__(mensagem)
        self.resultado = {"ok": False, "codigo": codigo, "erro": mensagem, **detalhes}


@dataclass(frozen=True)
class ChamadoRelacionado:
    id: str
    tipo: str
    escopo: str
    resumo: str
    status: str

    @classmethod
    def da_linha(cls, linha: sqlite3.Row):
        return cls(
            f"CH-{linha['id']}", linha["tipo"], linha["escopo"],
            linha["resumo"], linha["status"],
        )


@dataclass(frozen=True)
class Preparacao:
    """Argumentos normalizados e chamados apresentados na confirmação."""

    argumentos: tuple[tuple[str, str], ...]
    relacionados: tuple[ChamadoRelacionado, ...]


def resolver_servico(conexao: sqlite3.Connection, servico: str) -> str:
    nome = normalizar_texto(servico)
    candidatos = conexao.execute(
        """
        SELECT nome FROM servicos WHERE nome = ?
        UNION
        SELECT servico FROM aliases_servicos WHERE alias = ?
        ORDER BY 1
        """,
        (nome, nome),
    ).fetchall()
    if len(candidatos) == 1:
        return candidatos[0][0]
    if candidatos:
        raise ErroIncidente(
            "servico_ambiguo", f"Serviço '{servico}' é ambíguo. Peça esclarecimentos.",
            candidatos=[linha[0] for linha in candidatos],
        )

    disponiveis = conexao.execute("SELECT nome FROM servicos ORDER BY rowid").fetchall()
    raise ErroIncidente(
        "servico_desconhecido", f"Serviço '{servico}' não cadastrado.",
        servicos_disponiveis=[linha[0] for linha in disponiveis],
    )


def _numero_chamado(id_chamado: str) -> int:
    id_chamado = id_chamado.strip().upper()
    if not re.fullmatch(r"CH-[1-9][0-9]{0,17}", id_chamado):
        raise ErroIncidente("id_invalido", "Use um identificador no formato CH-1001.")
    return int(id_chamado[3:])


def _obter_chamado(conexao: sqlite3.Connection, id_chamado: str) -> sqlite3.Row:
    chamado = conexao.execute(
        "SELECT * FROM chamados WHERE id = ?", (_numero_chamado(id_chamado),),
    ).fetchone()
    if chamado is None:
        raise ErroIncidente("chamado_inexistente", f"Chamado {id_chamado} não encontrado.")
    return chamado


def _ativos(conexao: sqlite3.Connection, servico: str) -> list[sqlite3.Row]:
    return conexao.execute(
        """
        SELECT * FROM chamados WHERE servico = ?
        AND status IN ('aberto', 'em_atendimento') ORDER BY id
        """,
        (servico,),
    ).fetchall()


def _dados_chamado(linha: sqlite3.Row) -> dict:
    return {
        "id": f"CH-{linha['id']}",
        "servico": linha["servico"],
        "status": linha["status"],
        "prioridade": linha["prioridade"],
        "resumo": linha["resumo"],
        "tipo": linha["tipo"],
        "escopo": linha["escopo"],
    }


def consultar_status_servico(conexao: sqlite3.Connection, servico: str) -> dict:
    servico = resolver_servico(conexao, servico)
    linha = conexao.execute(
        "SELECT status, detalhes FROM servicos WHERE nome = ?", (servico,),
    ).fetchone()
    return {"ok": True, "servico": servico, **dict(linha)}


def buscar_chamados_abertos(conexao: sqlite3.Connection, servico: str) -> dict:
    servico = resolver_servico(conexao, servico)
    return {
        "ok": True, "servico": servico,
        "chamados": [_dados_chamado(linha) for linha in _ativos(conexao, servico)],
    }


def consultar_chamado(conexao: sqlite3.Connection, id_chamado: str) -> dict:
    chamado = _obter_chamado(conexao, id_chamado)
    observacoes = conexao.execute(
        "SELECT id, texto, autor, criado_em FROM observacoes WHERE chamado_id = ? ORDER BY id",
        (chamado["id"],),
    ).fetchall()
    return {
        "ok": True,
        "chamado": {
            **_dados_chamado(chamado),
            "criado_em": chamado["criado_em"],
            "autor": chamado["autor"],
            "observacoes": [dict(observacao) for observacao in observacoes],
        },
    }


def _normalizar_escopo(escopo: str) -> str:
    prefixo, separador, identificador = escopo.strip().partition(":")
    tipo = normalizar_texto(prefixo)
    if not separador and tipo in {"geral", "individual"}:
        return tipo
    if separador and tipo in {"setor", "individual"}:
        identificador = normalizar_texto(identificador).replace(" ", "-")
        if identificador:
            return f"{tipo}:{identificador}"
    raise ErroIncidente(
        "escopo_invalido", "Use geral, setor:<nome>, individual ou individual:<identificador>.",
    )


def normalizar_criacao(
    conexao: sqlite3.Connection, servico: str, prioridade: str,
    resumo: str, tipo: str, escopo: str,
) -> dict:
    servico = resolver_servico(conexao, servico)
    prioridade = normalizar_texto(prioridade)
    tipo = normalizar_texto(tipo).replace(" ", "_")
    escopo = _normalizar_escopo(escopo)

    if prioridade not in PRIORIDADES:
        raise ErroIncidente("prioridade_invalida", "Use baixa, media ou alta.")
    if tipo not in TIPOS_INCIDENTE:
        raise ErroIncidente(
            "tipo_invalido", "Tipo de incidente inválido.", tipos_disponiveis=list(TIPOS_INCIDENTE),
        )

    resumo_normalizado = normalizar_texto(resumo)
    if not resumo_normalizado:
        raise ErroIncidente("resumo_invalido", "O resumo precisa descrever o problema.")
    return {"servico": servico, "prioridade": prioridade, "resumo": resumo, "tipo": tipo, "escopo": escopo}


def preparar_criacao(
    conexao: sqlite3.Connection, servico: str, prioridade: str,
    resumo: str, tipo: str, escopo: str,
) -> Preparacao:
    dados = normalizar_criacao(conexao, servico, prioridade, resumo, tipo, escopo)
    servico, tipo, escopo = dados["servico"], dados["tipo"], dados["escopo"]
    resumo_normalizado = normalizar_texto(dados["resumo"])
    ativos = _ativos(conexao, servico)
    for chamado in ativos:
        mesmo_escopo = chamado["escopo"] == escopo
        mesma_classificacao = chamado["tipo"] == tipo
        mesmo_resumo = chamado["resumo_normalizado"] == resumo_normalizado
        # Um resumo idêntico sem identidade individual definida merece esclarecimento.
        if mesmo_escopo and (mesma_classificacao or mesmo_resumo):
            raise ErroIncidente(
                "chamado_duplicado", "Já existe um chamado ativo correspondente.",
                chamado=_dados_chamado(chamado),
            )

    return Preparacao(
        argumentos=tuple(dados.items()),
        relacionados=tuple(ChamadoRelacionado.da_linha(linha) for linha in ativos),
    )


def normalizar_observacao(id_chamado: str, texto: str) -> dict:
    return {"id_chamado": f"CH-{_numero_chamado(id_chamado)}", "texto": texto}


def preparar_observacao(
    conexao: sqlite3.Connection, id_chamado: str, texto: str, solicitacao_id: str,
) -> Preparacao:
    dados = normalizar_observacao(id_chamado, texto)
    chamado = _obter_chamado(conexao, dados["id_chamado"])
    existente = conexao.execute(
        "SELECT id FROM observacoes WHERE chamado_id = ? AND solicitacao_id = ? AND texto = ?",
        (chamado["id"], solicitacao_id, texto),
    ).fetchone()
    if existente:
        raise ErroIncidente(
            "observacao_duplicada", "Esta observação já foi registrada nesta solicitação.",
            chamado_id=f"CH-{chamado['id']}", observacao_id=existente["id"],
        )
    return Preparacao(
        argumentos=(("id_chamado", f"CH-{chamado['id']}"), ("texto", texto)),
        relacionados=(ChamadoRelacionado.da_linha(chamado),),
    )


def inserir_chamado(conexao: sqlite3.Connection, acao: Preparacao, usuario: str) -> dict:
    """Persiste uma preparação validada pelo executor, dentro da sua transação."""
    dados = dict(acao.argumentos)
    cursor = conexao.execute(
        """
        INSERT INTO chamados (
            servico, status, prioridade, resumo, resumo_normalizado, tipo, escopo, criado_em, autor
        ) VALUES (?, 'aberto', ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            dados["servico"], dados["prioridade"], dados["resumo"],
            normalizar_texto(dados["resumo"]), dados["tipo"], dados["escopo"],
            agora_utc(), usuario,
        ),
    )
    id_chamado = f"CH-{cursor.lastrowid}"
    return consultar_chamado(conexao, id_chamado)


def inserir_observacao(
    conexao: sqlite3.Connection, acao: Preparacao, usuario: str, solicitacao_id: str,
) -> dict:
    dados = dict(acao.argumentos)
    cursor = conexao.execute(
        """
        INSERT INTO observacoes (chamado_id, texto, autor, criado_em, solicitacao_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            _numero_chamado(dados["id_chamado"]), dados["texto"],
            usuario, agora_utc(), solicitacao_id,
        ),
    )
    return {
        "ok": True, "chamado_id": dados["id_chamado"], "observacao_id": cursor.lastrowid,
        "texto": dados["texto"],
    }
