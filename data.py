"""Dados simulados da central de suporte da empresa fictícia Horizonte."""

SERVICOS = {
    "vpn": {
        "status": "instavel",
        "detalhes": "Intermitência no acesso remoto à rede corporativa.",
    },
    "email": {
        "status": "operacional",
        "detalhes": "Envio e recebimento de mensagens operando normalmente.",
    },
    "erp": {
        "status": "operacional",
        "detalhes": "Sistema de gestão empresarial disponível.",
    },
    "internet": {
        "status": "indisponivel",
        "detalhes": "Falha no link principal da unidade corporativa.",
    },
}

CHAMADOS = [
    {
        "id": "CH-1001",
        "servico": "vpn",
        "status": "aberto",
        "prioridade": "alta",
        "resumo": "Funcionários não conseguem estabelecer a conexão VPN.",
    },
    {
        "id": "CH-1002",
        "servico": "vpn",
        "status": "em_atendimento",
        "prioridade": "alta",
        "resumo": "Conexões VPN são interrompidas após alguns minutos.",
    },
    {
        "id": "CH-1003",
        "servico": "vpn",
        "status": "aberto",
        "prioridade": "media",
        "resumo": "Acesso remoto intermitente no setor financeiro.",
    },
    {
        "id": "CH-1004",
        "servico": "vpn",
        "status": "resolvido",
        "prioridade": "baixa",
        "resumo": "Cliente VPN desatualizado em uma estação.",
    },
    {
        "id": "CH-1005",
        "servico": "internet",
        "status": "em_atendimento",
        "prioridade": "alta",
        "resumo": "Equipe de infraestrutura investiga a falha do link principal.",
    },
    {
        "id": "CH-1006",
        "servico": "email",
        "status": "aberto",
        "prioridade": "baixa",
        "resumo": "Usuário relata dificuldade individual para configurar o e-mail.",
    },
]

# Nomes alternativos podem apontar para mais de um serviço. Ex.: "rede".
ALIASES_SERVICOS = {
    "acesso remoto": ("vpn",),
    "rede privada virtual": ("vpn",),
    "e-mail": ("email",),
    "email corporativo": ("email",),
    "e-mail corporativo": ("email",),
    "correio eletrônico": ("email",),
    "sistema de gestão": ("erp",),
    "conexão internet": ("internet",),
    "rede": ("vpn", "internet"),
}

# Classificação dos registros da versão 0.1 baseada nos resumos originais.
CLASSIFICACAO_INICIAL = {
    "CH-1001": ("falha_acesso", "geral"),
    "CH-1002": ("intermitencia", "geral"),
    "CH-1003": ("intermitencia", "setor:financeiro"),
    "CH-1004": ("configuracao", "individual"),
    "CH-1005": ("indisponibilidade", "geral"),
    "CH-1006": ("configuracao", "individual"),
}
