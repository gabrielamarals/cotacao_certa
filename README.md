# ResolveAI 0.3

Agente de suporte técnico N1, gerenciamento de incidentes e recuperação de documentação técnica da empresa fictícia Horizonte. Usa Python, SQLite, NumPy, Qwen3 e EmbeddingGemma por meio do Ollama local.

## Executar no Windows

Na pasta do projeto, crie o ambiente virtual e instale as dependências se ainda não estiverem disponíveis.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Abra o Ollama e confirme a disponibilidade dos modelos com `ollama list`. Instale os modelos ausentes e execute a indexação administrativa antes de iniciar o agente.

```powershell
ollama pull qwen3:4b
ollama pull embeddinggemma
.\.venv\Scripts\python.exe indexar_documentos.py
.\.venv\Scripts\python.exe main.py
```

A indexação pode ser executada novamente quando os documentos forem alterados. Se a base e o modelo continuarem iguais, os embeddings persistidos serão reutilizados.

A inicialização cria `resolveai.db` na pasta do projeto e importa os dados iniciais uma única vez. O perfil padrão do terminal é `operador_n1` para exercícios de gerenciamento de incidentes.

Para iniciar uma sessão com acesso somente de leitura:

```powershell
.\.venv\Scripts\python.exe main.py --perfil consulta
```

Para experimentar em um banco separado:

```powershell
.\.venv\Scripts\python.exe indexar_documentos.py --banco .\teste-resolveai.db
.\.venv\Scripts\python.exe main.py --banco .\teste-resolveai.db
```

Digite `sair` para encerrar. A conversa é mantida em memória enquanto o terminal permanece aberto, permitindo responder a perguntas de esclarecimento.

## Exemplos de solicitações

- `Minha VPN não conecta. Existe alguma ocorrência aberta?`
- `O ERP está operacional?`
- `Minha VPN conecta e cai depois de alguns minutos. O que posso fazer de acordo com a documentação técnica?`
- `Busque na documentação técnica como resolver papel atolado na impressora.` (exemplo sem evidência relevante)
- `Consulte o chamado CH-1002 e suas observações.`
- `Abra um chamado de prioridade média para falha de acesso individual ao ERP. Estou recebendo um erro ao fazer login.`
- `Adicione ao chamado CH-1002 a observação de que a conexão caiu novamente.`

O terminal exibe as chamadas de ferramentas, seus resultados e a resposta gerada pelo modelo.

## SQLite e persistência

O banco possui sete tabelas.

| Tabela | Finalidade |
| --- | --- |
| `servicos` | Status e detalhes de cada serviço corporativo |
| `aliases_servicos` | Nomes alternativos que podem identificar um ou mais serviços |
| `chamados` | Incidentes, status, prioridade, resumo, tipo, escopo e autoria |
| `observacoes` | Observações vinculadas aos chamados |
| `auditoria` | Eventos de solicitação, avaliação, confirmação, referências recuperadas e resultado |
| `documentos` | Identificador, serviço, título, caminho, versão e data de indexação |
| `chunks` | Texto, seção, ordem, vetor binário, modelo, digest, dimensão e configuração |

O módulo `data.py` contém a carga inicial da versão 0.1 e uma classificação inicial dos seis chamados baseada nos resumos originais. Datas e autores históricos que não estavam disponíveis são mantidos como nulos. Os serviços e chamados iniciais preservam seus dados e IDs.

Uma transação cria o esquema, importa os dados e define a versão do esquema mediante `PRAGMA user_version`. A migração do esquema 1 para 2 adiciona as tabelas de conhecimento e o campo de referências da auditoria, preservando os registros anteriores. Nas próximas aberturas, o banco já inicializado é reutilizado. O módulo `database.py` habilita as chaves estrangeiras, usa consultas SQL parametrizadas e controla commit e rollback. Os testes utilizam bancos temporários, com as mesmas tabelas e restrições.

### Serviços iniciais

| Serviço | Status | Chamados ativos |
| --- | --- | --- |
| vpn | Instável | 3 |
| email | Operacional | 1 |
| erp | Operacional | 0 |
| internet | Indisponível | 1 |

`e-mail`, `acesso remoto` e `sistema de gestão` são exemplos de aliases. A expressão `rede` devolve os candidatos VPN e internet para esclarecimento. Os estados dos serviços continuam sendo dados da empresa simulada.

## Ferramentas e permissões

| Ferramenta | Consulta | Operador N1 |
| --- | --- | --- |
| `consultar_status_servico(servico)` | Sim | Sim |
| `buscar_chamados_abertos(servico)` | Sim | Sim |
| `consultar_chamado(id_chamado)` | Sim | Sim |
| `buscar_documentacao(consulta)` | Sim | Sim |
| `criar_chamado(servico, prioridade, resumo, tipo, escopo)` | Sem permissão | Com confirmação |
| `adicionar_observacao(id_chamado, texto)` | Sem permissão | Com confirmação |

O perfil é definido pelo argumento `--perfil`, e a identidade de auditoria vem do usuário do sistema operacional. A autorização dos perfis serve à demonstração local e pressupõe um operador confiável que controla a execução. Um ambiente multiusuário exigirá autenticação, perfis provisionados e controle de acesso ao arquivo do banco.

O executor disponibiliza ao modelo os esquemas de ferramentas permitidos. Ao receber uma chamada, confere novamente o perfil, o nome, as chaves, os tipos e os limites dos argumentos. O esquema da ferramenta contém apenas parâmetros de negócio. A permissão e a confirmação são obtidas pelo próprio programa.

## Aprovação humana e duplicidade

Para criar um chamado ou adicionar uma observação, o executor prepara os dados sem gravar o incidente. O terminal apresenta a ação e os valores exatos que serão registrados. Para criação, também apresenta os chamados ativos do serviço e solicita que o usuário confirme se o incidente proposto é distinto.

Somente `s` ou `sim` na pergunta específica após a apresentação aprova a operação. Campos adicionais como `confirmado` ou `perfil` na chamada de ferramenta são rejeitados. Cada proposta é imutável durante a avaliação. Uma recusa impede a repetição automática da mesma proposta naquela solicitação.

Em uma gravação aprovada, o executor inicia a transação de escrita e revalida as permissões e o estado do banco. Se os dados da proposta mudaram durante a espera, a operação é recusada para nova avaliação. O tempo de espera da confirmação ocorre fora de uma transação.

A identificação de um incidente considera serviço, tipo e escopo. Exemplos de escopo são `geral`, `setor:financeiro` e `individual`. Quando disponível, um identificador individual pode ser informado como `individual:<identificador>`. Os tipos aceitos são `falha_acesso`, `intermitencia`, `indisponibilidade`, `configuracao`, `desempenho`, `erro_aplicacao` e `outro`.

Chamados com status `aberto` ou `em_atendimento` possuem índices únicos parciais para a combinação de serviço, tipo e escopo, além de resumo normalizado dentro do mesmo serviço e escopo. Assim, incidentes equivalentes são bloqueados inclusive quando existem duas tentativas concorrentes. Chamados resolvidos ficam fora desses índices. A classificação de problemas semelhantes pode exigir esclarecimento do usuário.

Observações são acrescentadas ao histórico de um chamado existente e preservam seu status. Uma observação idêntica para o mesmo chamado durante uma solicitação é registrada uma única vez.

## Auditoria

Cada chamada é identificada por um ID de solicitação e um ID de execução. São registrados momento em UTC, usuário, perfil, ferramenta, argumentos, evento, código de resultado, ID do chamado quando disponível e IDs dos chunks recuperados em uma consulta documental.

Os campos de texto livre são representados no log por tamanho e hash SHA-256, enquanto o conteúdo dos chamados e observações fica nas respectivas tabelas. Solicitações inválidas, recusas de permissão, duplicidades e cancelamentos também possuem registros. A gravação do incidente e seu evento de sucesso fazem parte da mesma transação. Se ocorrer uma falha, a transação é desfeita.

A auditoria é persistente no SQLite local. Usuários com acesso direto ao arquivo do banco possuem capacidade de alterá-lo. A criação inicial do banco e a auditoria são operações técnicas automáticas.

## RAG e base de conhecimento

Os manuais em `conhecimento/` descrevem sintomas, diagnóstico N1, orientações e encaminhamento técnico para VPN, ERP, internet e e-mail. São documentos fictícios da empresa Horizonte.

### Indexação

1. Leia os documentos Markdown. Cada arquivo usa o nome do serviço como prefixo, por exemplo `vpn.md` ou `vpn-acesso.md`.
2. Divida o texto por seções. Se uma seção ultrapassar 180 palavras, use janelas de até 180 palavras com sobreposição de 30 palavras.
3. Gere um embedding para cada chunk com `EmbeddingGemma`. O modelo recebe o título da seção e o texto. O procedimento de recuperação utiliza os prefixos específicos do modelo.
4. Normalize o vetor pela norma L2 e armazene-o em SQLite como um BLOB de floats de 32 bits, junto do seu documento, seção, identificador estável e versão.
5. Preserve o índice atual enquanto os novos vetores são gerados. Quando estiverem prontos, substitua o índice inteiro em uma transação. Uma falha mantém a última versão confirmada.

A identidade do modelo é composta pelo nome e digest do Ollama. A configuração de chunking e o hash SHA-256 dos documentos também são persistidos. Se o modelo ou configuração forem alterados, a recuperação solicita reindexação.

A base inicial contém quatro documentos e doze chunks. O modelo instalado gera 768 dimensões. A indexação é um comando de manutenção executado pelo operador fora do agent loop, e a busca do agente não modifica os documentos.

### Busca semântica

A função `buscar_documentacao(consulta)` converte a consulta em um vetor e compara esse vetor com a matriz dos embeddings recuperados do SQLite.

`cos(A, B) = (A · B) / (||A|| × ||B||)`

Após a normalização, o cálculo é o produto escalar entre vetores unitários. O NumPy calcula as pontuações, ordena os resultados e retorna até três chunks com similaridade mínima de 0,55. É uma busca exata adequada ao pequeno volume do projeto. O limite é experimental e representa similaridade, sem interpretação como probabilidade ou confiança na solução.

Na avaliação local, uma pergunta sobre quedas da VPN recuperou o trecho específico com similaridade aproximada de 0,73. Consultas sobre senha expirada também recuperaram a seção de autenticação. Perguntas sobre atolamento de impressora e tela azul de hardware na VPN ficaram abaixo do limite e não receberam trechos.

### Fundamentação e referências

O Qwen3 recebe os textos e identificadores selecionados pela ferramenta. Para orientar procedimentos técnicos, deve consultar a documentação e citar os IDs dos trechos relevantes, por exemplo `[KB-VPN#001]`. Consulta operacional, abertura e observação de chamados permanecem disponíveis separadamente.

O agente mantém as referências recuperadas na solicitação atual, verifica os IDs apresentados pelo modelo e adiciona uma lista de fontes construída pelo Python. Se uma consulta documental falhar ou não encontrar evidências suficientes, o backend preserva os fatos operacionais confirmados e informa a falta de fundamento para uma solução específica.

A validação verifica a origem das referências. A adequação de cada recomendação ao texto recuperado ainda depende da qualidade da recuperação e da interpretação do modelo. Similaridade semântica e correção factual são propriedades diferentes.

## Agent loop e tool calling

O `agent.py` fornece os esquemas das ferramentas ao Ollama via `tools`. O modelo pode solicitar uma função e seus argumentos, por exemplo:

```json
{
  "function": {
    "name": "consultar_status_servico",
    "arguments": {"servico": "vpn"}
  }
}
```

O executor valida a solicitação. O resultado é adicionado ao histórico com o papel `tool` e devolvido ao modelo, que decide como prosseguir. Cada entrada do usuário admite até cinco consultas ao modelo. Se a quinta resposta ainda solicitar ferramentas, o agente encerra a investigação, preservando os resultados anteriores. Uma rodada pode conter várias chamadas.

O cliente Ollama e o executor são recebidos como dependências de `responder_solicitacao`. Isso permite testar o fluxo com um cliente falso e bancos temporários, mesmo com o Ollama desligado.

## Estrutura

| Arquivo | Responsabilidade |
| --- | --- |
| `main.py` | Interface de terminal e coleta da confirmação |
| `agent.py` | Prompt de sistema, histórico e agent loop |
| `tools.py` | Esquemas, validação, execução e auditoria |
| `autorizacao.py` | Contexto do usuário, permissões e proposta imutável |
| `incidentes.py` | Regras de negócio e operações SQL dos incidentes |
| `database.py` | Criação do banco, migração, conexão e transações |
| `data.py` | Dados iniciais da empresa |
| `normalizacao.py` | Normalização de textos utilizada na migração e nas consultas |
| `conhecimento/` | Manuais técnicos simulados e versionáveis |
| `embeddings.py` | Adaptador do Ollama para embeddings de textos e consultas |
| `rag.py` | Chunking, indexação persistente, normalização e busca por cosseno |
| `indexar_documentos.py` | Comando de indexação administrativa |
| `tests/` | Testes automatizados |

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes verificam a preservação da versão 0.1, migração repetível, persistência, permissões, validação, confirmações, cancelamentos, aliases, duplicidades concorrentes, observações, auditoria e falhas transacionais. Na V0.3, também verificam migração da base existente, divisão dos textos, similaridade do cosseno, persistência, ausência de resultados relevantes, incompatibilidade de embeddings, reindexação segura e validação de referências. Os testes de RAG usam um provedor de embeddings falso. As respostas generativas do modelo também merecem avaliação com exemplos reais no terminal, pois podem surgir alucinações.

## Referências

- [Tool calling do Ollama](https://docs.ollama.com/capabilities/tool-calling)
- [Embeddings no Ollama](https://docs.ollama.com/capabilities/embeddings)
- [EmbeddingGemma](https://ollama.com/library/embeddinggemma)
- [Normas vetoriais do NumPy](https://numpy.org/doc/stable/reference/generated/numpy.linalg.norm.html)
- [SQLite no Python](https://docs.python.org/3/library/sqlite3.html)
- [Índices únicos parciais do SQLite](https://www.sqlite.org/partialindex.html)
- [Transações do SQLite](https://www.sqlite.org/lang_transaction.html)
