"""Identidade local, permissões e proposta de escrita que o usuário avalia."""

from dataclasses import dataclass

from incidentes import Preparacao

PERMISSOES = {
    "consulta": frozenset({"leitura"}),
    "operador_n1": frozenset({"leitura", "escrita"}),
}


@dataclass(frozen=True)
class ContextoUsuario:
    """Identidade declarada pelo ambiente local e perfil selecionado no terminal."""

    usuario: str
    perfil: str

    def permite(self, permissao: str) -> bool:
        return bool(self.usuario.strip()) and permissao in PERMISSOES.get(self.perfil, ())


@dataclass(frozen=True)
class PropostaEscrita:
    execucao_id: str
    solicitacao_id: str
    contexto: ContextoUsuario
    ferramenta: str
    preparacao: Preparacao
