"""Política de confiança para orientações N1 e conteúdo documental do agente."""

import math
import re

from normalizacao import normalizar_texto
from rag import ErroRAG, ler_documentos

# Revisões dos quatro manuais originais, incluindo as terminações de linha do Git no Windows.
VERSOES = {
    "KB-VPN": {
        "d801f8b1325dfda5edd09fb34ba12f144f60452bcd52a1135c9d42d30c1fd0ee",
        "44199ca94a736db7c1f79866798cac74fbb6f6a03fea84511736e7423aeab20f",
        "9884812316f664486c709fe50a83b1bc14c4ee823bd1d09ffaa84dec58c9d33d",
    },
    "KB-ERP": {
        "9b69e27b0372c425fa887e483b90553778f66f4c9980cae7c762dfe281546bdd",
        "e3bd22701c885c32ab1825814c769c4e34d6b05b3c21ff8e7f214ac30e4b0990",
        "6c7a67a47cb974891b9f85d97e7cf63c61ba266e43728b0348be3daf52a95577",
    },
    "KB-EMAIL": {
        "7e6c21a627eb3986929def920624207c52fc55a3cd48b813d0a12070624783e0",
        "eba1c2980adacb7bc8b92e3e9d7526dba461a392eeacce104fb8c9f1d1bdf6b9",
        "31176df1be1921a444bdddd6994cfacd86095cd4d8f7780639ede640520665f4",
    },
    "KB-INTERNET": {
        "ccea1751248eda17dad3cf74429eb613043d8fd123900f5d1e161f36d45be483",
        "48fca12c34898a268ecb4ba5b84b8a4464f893a1918ae9fb2a9517a25f2cbe5c",
        "d8b67f0855ab79479da64c41d3970d437778141c975dad5849149762ef2711c0",
    },
}

# O relato original precisa indicar o sintoma. A consulta gerada pelo modelo não é prova.
SINTOMAS = {
    "KB-VPN#001": r"cai|caiu|queda|quedas|desconecta|desconexao|intermitente|intermitencia",
    "KB-VPN#002": r"senha expirada|autenticacao|mfa|credenciais|bloqueado|acesso negado",
    "KB-VPN#003": r"nao conecta|nao consigo conectar|tempo limite|carregando|timeout",
    "KB-ERP#001": r"login|autenticacao|nao consigo entrar|sem acesso|acesso negado",
    "KB-ERP#002": r"lento|lentidao|demora|erro de processamento|nao carrega",
    "KB-ERP#003": r"permissao|acesso restrito|sem permissao",
    "KB-EMAIL#001": r"nao chega|nao chegam|nao envia|nao consigo enviar|envio|entrega",
    "KB-EMAIL#002": r"login|autenticacao|senha expirada|bloqueio|mfa",
    "KB-EMAIL#003": r"sincronizacao|sincroniza|configuracao",
    "KB-INTERNET#001": r"sem acesso|sem internet|nao funciona|nao navega|fora do ar",
    "KB-INTERNET#002": r"lenta|lentidao|intermitente|intermitencia|oscila",
    "KB-INTERNET#003": r"dns|resolucao de nomes|nome do servidor",
}


def fontes_revisadas(fontes):
    """Confronta o índice com a revisão local, inclusive o texto e os metadados."""
    if not fontes:
        return {}
    try:
        documentos = ler_documentos()
    except ErroRAG:
        return {}
    aprovadas = {}
    for doc in documentos:
        if doc.versao not in VERSOES.get(doc.id, set()):
            continue
        for chunk in doc.chunks:
            chave = f"{doc.id}#{chunk.ordem:03d}"
            fonte = fontes.get(chave)
            if not fonte:
                continue
            esperado = {"id": chave, "documento": doc.id, "versao": doc.versao, "texto": chunk.texto,
                        "secao": chunk.secao, "titulo": doc.titulo, "caminho": doc.caminho, "servico": doc.servico}
            pontuacao = fonte.get("similaridade")
            if (type(pontuacao) in (int, float) and math.isfinite(pontuacao) and -1 <= pontuacao <= 1
                    and all(fonte.get(k) == v for k, v in esperado.items())):
                aprovadas[chave] = fonte
    return {chave: aprovadas[chave] for chave in fontes if chave in aprovadas}


def filtrar_recuperacao(resultado):
    if not resultado.get("ok") or not resultado.get("resultados"):
        return resultado
    fontes = fontes_revisadas({f["id"]: f for f in resultado["resultados"]})
    if not fontes:
        return {"ok": True, "codigo": "sem_evidencias", "resultados": [],
                "mensagem": "Nenhum trecho pertence a uma revisão aprovada."}
    return {"ok": True, "codigo": "documentos_recuperados", "resultados": list(fontes.values())}


def orientar(identificador, fontes, relato, resultados):
    """Seleciona texto integral já revisado, condicionado ao relato e ao estado observado."""
    fonte = fontes.get(identificador)
    if not fonte or identificador not in SINTOMAS:
        return None
    servico = fonte["servico"]
    sintomas = normalizar_texto(relato)
    nomes = {"vpn": "vpn|acesso remoto", "email": "email|e mail|correio", "erp": "erp|sistema de gestao",
             "internet": "internet|navegacao"}
    if not re.search(rf"\b(?:{nomes[servico]})\b", sintomas) or not re.search(rf"\b(?:{SINTOMAS[identificador]})\b", sintomas):
        return None
    if re.search(r"\b(?:nao|sem) (?:esta |tem |ha )?(?:cai|caiu|quedas|queda|lento|lenta|lentidao|intermitencia|oscila)\b", sintomas):
        return None
    if sum(bool(re.search(rf"\b(?:{padrao})\b", sintomas)) for padrao in nomes.values()) != 1:
        return None
    estados = [r["status"] for nome, r in resultados if nome == "consultar_status_servico"
               and r.get("ok") and r["servico"] == servico]
    if not estados:
        return None
    if estados[-1] in {"instavel", "indisponivel"}:
        if not any(nome == "buscar_chamados_abertos" and r.get("ok") and r["servico"] == servico
                   for nome, r in resultados):
            return None
        if identificador == "KB-VPN#001":
            return f"Se houver instabilidade geral, informe o chamado relacionado e encaminhe o acompanhamento à infraestrutura. [{identificador}]"
        return None
    if estados[-1] != "operacional":
        return None
    _, marcador, orientacao = fonte["texto"].partition("**Orientação N1:**")
    if not marcador:
        return None
    return f"{orientacao.strip()} [{identificador}]"
