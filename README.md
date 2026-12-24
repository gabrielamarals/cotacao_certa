# ResolveAI 0.7 — Integração MCP, investigação N2 e auditoria

Agente de suporte técnico N1, gerenciamento de incidentes, recuperação de documentação técnica e investigação N2 em um ambiente simulado ou no laboratório local Horizonte. Usa Python, LangGraph, SQLite, NumPy, Qwen3 e EmbeddingGemma por meio do Ollama local. O laboratório real utiliza FastAPI, PostgreSQL, Docker Compose e Prometheus.

## V0.7 — Integração MCP (Model Context Protocol)

O ResolveAI é o host de um cliente MCP local; o servidor disponibiliza somente
três ferramentas de leitura do observador. O LangGraph, o executor de
ferramentas e as regras de diagnóstico continuam responsáveis pelas decisões.

```mermaid
flowchart TD
    G["LangGraph: investigação N2"] --> E["Executor: validação, permissão e auditoria"]
    E --> T{"Transporte do laboratório"}
    T -->|local, padrão| R["InfraestruturaReal"]
    T -->|MCP| C["ClienteMCP: initialize, list_tools, call_tool"]
    C -->|stdio| S["Servidor MCP: catálogo somente leitura"]
    S --> R
    R --> O["Observador HTTP do laboratório"]
    E --> D["SQLite e RAG locais"]
```

| Arquivo | Responsabilidade |
| --- | --- |
| `servidor_mcp.py` | Servidor SDK MCP via stdio; reutiliza `InfraestruturaReal` |
| `cliente_mcp.py` | Descoberta, verificação de catálogo, prazo e adaptação do retorno |
| `contrato_mcp.py` | Esquemas fechados e validação de evidências em ambas as pontas |
| `avaliacao_mcp.py` | Comparação de transporte com modelo e embeddings de teste fixos |
| `tests/test_mcp.py` | Protocolo real, recusas, timeout e investigação completa sem Ollama |

O servidor anuncia `consultar_status_servico` (erp, banco_erp ou todos),
`consultar_logs` e `consultar_metricas` (erp ou banco_erp). Não recebe URLs,
credenciais, comandos de shell ou operações de escrita. A topologia de
dependências continua local, mas todos os estados observados são obtidos
pelo transporte selecionado. A auditoria identifica `LAB-REAL-MCP` nas
sessões MCP e `LAB-REAL` no modo HTTP. Checkpoints preservam o transporte.

O cliente inicia um subprocesso local por consulta e realiza handshake,
descoberta e chamada; isso privilegia isolamento e simplicidade nesta versão,
com custo de latência. Um catálogo diferente ou evidência inválida é recusado.
Indisponibilidade não gera dados inventados nem fallback automático. O executor
continua aplicando os limites globais N2. MCP não substitui autenticação
empresarial: o servidor é destinado a subprocessos locais confiáveis, sem
porta de rede exposta. Chamadas externas diretas ao servidor não passam pela
auditoria do ResolveAI.

### Experimentar a V0.7

Instale também as dependências novas no mesmo ambiente virtual. O teste
controlado não requer Docker, Ollama nem modelos baixados:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -c "from cliente_mcp import ClienteMCP; print(ClienteMCP().descobrir())"
.\.venv\Scripts\python.exe avaliacao_mcp.py --saida avaliacao/comparacao_v07_mcp.json
```

Para usar o laboratório real, inicie Docker Desktop e Ollama, indexe a
documentação e execute:

```powershell
.\.venv\Scripts\python.exe -m laboratorio.operar iniciar
.\.venv\Scripts\python.exe main.py --modo n2 --infraestrutura real --transporte mcp --perfil consulta
```

Relato de exemplo: "Usuários não conseguem consultar pedidos no ERP."
O modo local anterior continua disponível com `--transporte local` ou
sem informar o argumento. Uma sessão já iniciada deve ser retomada com
o transporte original. Para comparar no Docker com o mesmo modelo:

```powershell
.\.venv\Scripts\python.exe avaliar_lab.py --transporte local
.\.venv\Scripts\python.exe avaliar_lab.py --transporte mcp
```

Consulte o [relatório V0.7](avaliacao/RELATORIO_V07.md) para resultados,
metodologia e limitações, e o [SDK oficial de Python](https://github.com/modelcontextprotocol/python-sdk)
para os métodos do protocolo.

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

A inicialização cria `resolveai.db` na pasta do projeto e importa os dados iniciais uma única vez. O modo N1 continua sendo o padrão. O perfil padrão do terminal é `operador_n1` para exercícios de gerenciamento de incidentes.

Para iniciar uma sessão com acesso somente de leitura:

```powershell
.\.venv\Scripts\python.exe main.py --perfil consulta
```

Para experimentar em um banco separado:

```powershell
.\.venv\Scripts\python.exe indexar_documentos.py --banco .\teste-resolveai.db
.\.venv\Scripts\python.exe main.py --banco .\teste-resolveai.db
```

Digite `sair` para encerrar. Cada sessão recebe um identificador exibido no terminal. O estado e o histórico N1 são persistidos em checkpoints SQLite e podem ser recuperados após fechar o programa. Para retomar, utilize o identificador informado, mantendo o mesmo banco de dados.

```powershell
.\.venv\Scripts\python.exe main.py --thread <identificador-da-sessao>
```

Em uma aprovação pendente, `Ctrl+C` encerra o terminal preservando a execução. Ao reabrir a sessão, a proposta é apresentada novamente. `s` ou `sim` confirma; `n` ou uma resposta diferente recusa. O modo e a fonte de infraestrutura são recuperados do cadastro da sessão. Consulte a [arquitetura do grafo](ORQUESTRACAO.md) para os detalhes de persistência e idempotência.

O modo opcional `--modo auto` utiliza o mesmo Qwen3 para selecionar a rota de atendimento. Uma fonte N2 precisa estar configurada explicitamente, por exemplo `--modo auto --infraestrutura real` ou `--modo auto --cenario CEN-014`.

## Investigação N2 no ambiente simulado

Liste os cenários disponíveis e selecione um deles.

```powershell
.\.venv\Scripts\python.exe main.py --listar-cenarios
.\.venv\Scripts\python.exe main.py --modo n2 --cenario CEN-014
```

Digite `investigar` para usar o relato do cenário selecionado ou informe um relato próprio. O modo N2 carrega um snapshot de infraestrutura isolado dos chamados operacionais. As consultas de status, chamados, logs e métricas usam exclusivamente dados simulados. O SQLite continua armazenando a documentação e a auditoria de ferramentas.

A investigação simulada é de leitura inclusive no perfil operador N1. A abertura e a inclusão de observações em chamados continuam disponíveis no modo N1, com as mesmas regras de autorização. O simulador consulta seus snapshots locais. As ferramentas N2 não executam comandos nem alteram configurações ou infraestrutura.

## Investigação N2 no laboratório real

Com o Docker Desktop iniciado, prepare o laboratório e selecione a fonte real no terminal.

A [documentação do laboratório](laboratorio/README.md) descreve os containers, as consultas de monitoramento, os cenários reproduzíveis de falha, a restauração e os testes com Docker. Para executar a suíte completa de desenvolvimento, instale também as dependências do laboratório.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe indexar_documentos.py
.\.venv\Scripts\python.exe -m laboratorio.operar iniciar
.\.venv\Scripts\python.exe main.py --modo n2 --infraestrutura real
```

Exemplo de relato: `Usuários relatam dificuldades ao consultar pedidos no ERP. Investigue o componente afetado.` A investigação usa as sondas HTTP, logs estruturados e métricas coletadas pelo Prometheus, além do cadastro local de chamados e da documentação técnica indexada. A cobertura do monitoramento real inclui o ERP e seu PostgreSQL. Os outros serviços continuam disponíveis no modo simulado. Se o observador não estiver disponível, a ferramenta retorna um erro auditado; sem evidências suficientes, a causa raiz permanece inconclusiva.

A comunicação do agente com o observador ocorre exclusivamente por HTTP GET em `127.0.0.1:18081`. O adaptador `infraestrutura_real.py` normaliza as respostas no mesmo contrato de evidências que o simulador utiliza. A regra de confirmação exige logs e métricas de fontes distintas, estado atual compatível e, para falhas internas no ERP, verificação do banco. As fontes e horários acompanham os identificadores de cada observação. Os chamados existentes e os manuais informam o contexto, e as hipóteses são validadas pelo backend. As ferramentas N2 são somente de leitura em ambas as fontes. O operador aplica e restaura falhas usando o script isolado `laboratorio.operar`.

Para executar os testes unitários e as avaliações reais (Docker e Ollama iniciados):

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m laboratorio.testar_lab
.\.venv\Scripts\python.exe avaliar_lab.py
```

O avaliador utiliza o mesmo relato nos quatro cenários, provoca a falha por meio do operador, espera que as sondas reflitam a condição e compara o diagnóstico com o gabarito. Os relatórios registram acertos, latência, chamadas, falhas e evidências. Ao final, o laboratório é restaurado. Consulte [laboratorio/VALIDACAO.md](laboratorio/VALIDACAO.md) para os resultados obtidos.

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

O banco operacional possui dez tabelas.

| Tabela | Finalidade |
| --- | --- |
| `servicos` | Status e detalhes de cada serviço corporativo |
| `aliases_servicos` | Nomes alternativos que podem identificar um ou mais serviços |
| `chamados` | Incidentes, status, prioridade, resumo, tipo, escopo e autoria |
| `observacoes` | Observações vinculadas aos chamados |
| `auditoria` | Eventos de solicitação, avaliação, confirmação, referências recuperadas e resultado |
| `documentos` | Identificador, serviço, título, caminho, versão e data de indexação |
| `chunks` | Texto, seção, ordem, vetor binário, modelo, digest, dimensão e configuração |
| `threads_grafo` | Identidade local, modo e fonte de uma sessão |
| `solicitacoes_grafo` | Vínculo da solicitação à sessão e reservas de orçamento |
| `operacoes_escrita` | Proposta, decisão e resultado idempotente de uma operação |

O módulo `data.py` contém a carga inicial da versão 0.1 e uma classificação inicial dos seis chamados baseada nos resumos originais. Datas e autores históricos que não estavam disponíveis são mantidos como nulos. Os serviços e chamados iniciais preservam seus dados e IDs.

Uma transação cria o esquema, importa os dados e define a versão do esquema mediante `PRAGMA user_version`. A migração 1 para 2 adiciona o RAG e as referências de auditoria. A migração 2 para 3 adiciona o ID de cenário e a duração às entradas de auditoria. A migração 3 para 4 acrescenta as três tabelas de orquestração, preservando os dados anteriores. O `database.py` habilita chaves estrangeiras, consultas parametrizadas e transações. O `SqliteSaver` do LangGraph mantém os checkpoints em um segundo arquivo, `resolveai.db.checkpoints.db` (ou o nome correspondente ao banco selecionado).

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

O argumento `--perfil` escolhe uma **permissão local de laboratório**. O nome em auditoria vem de `getpass.getuser()`, que pode refletir variáveis de ambiente. O próprio operador controla o terminal e pode escolher o perfil. A verificação de permissões e a confirmação humana limitam o que o agente pode executar nesse contexto. O laboratório não autentica a identidade empresarial nem comprova a titularidade de um perfil.

Para implantação corporativa, a identidade precisa ser verificada por um provedor confiável e os perfis devem vir de uma política administrada no servidor. O backend deve verificar a identidade, o escopo e a autorização em cada operação e retomada. Acesso ao SQLite, aos checkpoints e à auditoria exige proteção do sistema operacional e controle de acesso independente do terminal.

O executor disponibiliza ao modelo os esquemas de ferramentas permitidos. Ao receber uma chamada, confere novamente o perfil, o nome, as chaves, os tipos e os limites dos argumentos. O esquema da ferramenta contém apenas parâmetros de negócio. A permissão e a confirmação são obtidas pelo próprio programa.

## Aprovação humana e duplicidade

Para criar um chamado ou adicionar uma observação, o executor prepara os dados sem gravar o incidente. O terminal apresenta a ação e os valores exatos que serão registrados. Para criação, também apresenta os chamados ativos do serviço e solicita que o usuário confirme se o incidente proposto é distinto.

Somente `s` ou `sim` na pergunta específica após a apresentação aprova a operação. Campos adicionais como `confirmado` ou `perfil` na chamada de ferramenta são rejeitados. Cada proposta é imutável durante a avaliação. Uma recusa impede a repetição automática da mesma proposta naquela solicitação.

Em uma gravação aprovada, o executor inicia a transação de escrita e revalida as permissões e o estado do banco. Se os dados da proposta mudaram durante a espera, a operação é recusada para nova avaliação. O tempo de espera da confirmação ocorre fora de uma transação. O nó `aprovar` usa `interrupt()` e `Command(resume=...)`; a operação de escrita utiliza uma chave derivada da sessão, da solicitação, da ferramenta e dos argumentos normalizados. O efeito de negócio, o resultado recuperável e o evento de sucesso são confirmados na mesma transação. Se o processo falhar após o commit, a retomada recupera o resultado original.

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

A base da V0.4 contém quatro documentos e dezesseis chunks, incluindo seções de investigação N2. O modelo instalado gera 768 dimensões. A indexação é um comando de manutenção executado pelo operador fora do agent loop, e a busca do agente não modifica os documentos.

### Busca semântica

A função `buscar_documentacao(consulta)` converte a consulta em um vetor e compara esse vetor com a matriz dos embeddings recuperados do SQLite.

`cos(A, B) = (A · B) / (||A|| × ||B||)`

Após a normalização, o cálculo é o produto escalar entre vetores unitários. O NumPy calcula as pontuações, ordena os resultados e retorna até três chunks com similaridade mínima de 0,55. É uma busca exata adequada ao pequeno volume do projeto. O limite é experimental e representa similaridade, sem interpretação como probabilidade ou confiança na solução.

Na avaliação local, uma pergunta sobre quedas da VPN recuperou o trecho específico com similaridade aproximada de 0,73. Consultas sobre senha expirada também recuperaram a seção de autenticação. Perguntas sobre atolamento de impressora e tela azul de hardware na VPN ficaram abaixo do limite e não receberam trechos.

### Fundamentação e referências

O RAG recupera trechos por similaridade. Antes de apresentar os resultados ao agente, `procedimentos.py` verifica a versão SHA-256 do manual e compara o texto e os metadados do trecho com a revisão local. Para o N1, o modelo recebe identificadores e seções aprovadas. O N2 pode usar os trechos revisados na síntese. O índice de busca por si só não autoriza um procedimento.

No N1, o Qwen3 seleciona um procedimento como `{"procedimento":"KB-VPN#001"}`. O Python verifica a recuperação na solicitação atual, o serviço e os sintomas no relato e o status consultado. Para uma VPN instável, também exige a consulta de chamados e orienta o acompanhamento da ocorrência. Com a VPN operacional, pode apresentar a orientação integral do manual, incluindo a tentativa única de reconexão e as ressalvas de segurança. A resposta usa o texto revisado. Uma citação anexada a texto livre não libera a recomendação.

Consultas operacionais, esclarecimentos e confirmações de escrita usam respostas controladas. Sem fundamento para orientar, o agente preserva os fatos disponíveis e informa a insuficiência de evidências. A seleção por sintomas é conservadora e pode exigir esclarecimento em relatos ambíguos, com múltiplos serviços ou sinônimos ainda desconhecidos. Uma nova versão do manual exige revisão do catálogo e reindexação antes de orientar automaticamente. O índice RAG de baixo nível continua disponível para pesquisa de documentos.

## Investigação autônoma N2

O diretório `simulacao/` guarda a topologia e 20 cenários com relatos, estados, logs, métricas, chamados e eventos de mudança. Cada cenário usa um horário de referência fixo. As métricas incluem amostras anteriores e atuais quando disponíveis. O histórico de incidentes semelhantes é fictício e independente do caso atual.

Além das ferramentas de consulta e do RAG, o laboratório dispõe de cinco ferramentas.

| Ferramenta | Dados retornados |
| --- | --- |
| `consultar_logs(servico)` | Eventos com códigos, horários e fonte |
| `consultar_metricas(servico)` | Medições com valores, unidades, horários e fonte |
| `consultar_dependencias(servico)` | Dependências diretas e seus estados |
| `consultar_alteracoes_recentes(servico)` | Eventos de mudança no cenário |
| `buscar_incidentes_semelhantes(consulta)` | Histórico relacionado por termos do relato |

### Evidências, hipóteses e confirmação

A investigação disponibiliza ferramentas nativas do Ollama e um esquema JSON para o planejamento. O modelo seleciona as consultas iniciais a partir do relato. Se o modelo oferecer um plano JSON, o programa converte as seleções validadas em chamadas compatíveis com o mesmo executor. Esse formato reduz respostas longas e truncadas no Qwen3 local. O controlador examina a cobertura das evidências recuperadas e completa lacunas de status, logs, métricas, dependências e documentação com base nos componentes observados. Se ainda houver incerteza, consulta mudanças e histórico quando houver orçamento. Os relatórios distinguem as chamadas nativas, os planos estruturados do modelo e as verificações de cobertura. O controlador não acessa os resultados esperados dos cenários. Os resultados recuperados possuem IDs e são acumulados por solicitação. O próprio backend gera fatos e lista serviços cujo estado degradado foi observado. O modelo propõe hipóteses estruturadas em uma síntese JSON e o Python valida a proposta.

A causa raiz somente aparece como confirmada quando uma regra explícita encontra, no mesmo componente:

- Um evento direto de falha com código reconhecido nos últimos 30 minutos.
- A métrica associada acima ou abaixo do limite definido para a falha, conforme o indicador.
- Correlação de até dez minutos entre log e métrica, coletados em fontes distintas.
- Estado degradado observado e, para impactos em cascata, um caminho de dependência observado até a raiz.
- Ausência de uma medição mais recente ou estado observado que contradiga a hipótese.

Os limites são parâmetros da empresa fictícia para exercitar as regras. Um alerta antigo, um incidente semelhante, um documento ou uma mudança de configuração não são suficientes para confirmar uma causa atual. Duas causas corroboradas sem uma origem única mantêm o diagnóstico inconclusivo.

O diagnóstico contém o relato, o problema identificado a partir dos estados, hipóteses classificadas, evidências favoráveis e contrárias, serviços afetados, causa raiz validada, próximos passos e referências RAG. As referências são obtidas do registro de evidências e da busca atual. A restrição do catálogo de causas e dos passos recomendados ajuda a impedir que texto livre do modelo seja apresentado como constatação.

### Orçamento da investigação

O N2 permite até oito chamadas do modelo (uma reservada para síntese), dezesseis chamadas de ferramentas e um prazo global de 240 segundos. A coleta encerra quando uma causa única é corroborada com consulta documental, quando esgota as verificações de cobertura ou quando o orçamento termina. Uma conclusão prematura do modelo sem observações suficientes pode provocar novo pedido de investigação. O prazo restante ajusta o timeout das chamadas Ollama e embeddings. Interrupções e respostas estruturadas inválidas são registradas, com diagnóstico parcial conservador.

Medições simultâneas que discordam sobre o limiar impedem a confirmação daquela hipótese. O validador conserva os IDs favoráveis e contrários. Cada investigação registra suas ferramentas no SQLite, incluindo cenário, IDs de evidência recuperados e duração. A confirmação humana continua obrigatória no modo N1 para alterações de chamados.

## Orquestração e tool calling

O nó de suporte N1 fornece os esquemas do executor ao Ollama via `tools`. O modelo pode solicitar uma função e seus argumentos, por exemplo:

```json
{
  "function": {
    "name": "consultar_status_servico",
    "arguments": {"servico": "vpn"}
  }
}
```

O executor valida a solicitação e o LangGraph controla a sequência de nós. O resultado é adicionado ao histórico com o papel `tool` e devolvido ao modelo, que decide como prosseguir. O N1 admite até cinco consultas ao modelo e 16 chamadas de ferramentas por solicitação. Se a quinta resposta ainda solicitar ferramentas, o agente encerra a investigação, preservando os resultados anteriores. Uma rodada pode conter várias chamadas. As reservas de orçamento são persistidas antes das chamadas, inclusive em retomadas após falha.

Os nós recebem o cliente Ollama e o executor pelo contexto de execução. As APIs `responder_solicitacao` e `investigar` também usam o grafo, preservando seus contratos. Isso permite testar o fluxo com clientes falsos e bancos temporários. O [diagrama e as decisões de orquestração](ORQUESTRACAO.md) descrevem as arestas e a retomada.

## Estrutura

| Arquivo | Responsabilidade |
| --- | --- |
| `main.py` | Interface de terminal e coleta da confirmação |
| `agent.py` | Prompt N1, validação das referências e API síncrona |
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
| `simulador.py` | Leitura de cenários fictícios e ferramentas de infraestrutura |
| `simulacao/` | Topologia e snapshots de incidentes |
| `investigacao.py` | Contratos, prompts, limites e API N2 |
| `estado_grafo.py` | Estado tipado persistível e contexto de execução |
| `grafo.py` | Nós, arestas condicionais e orçamento da investigação |
| `sessoes.py` | Sessões, checkpoints, isolamento e retomada |
| `escritas.py` | Operações de escrita duráveis e idempotentes |
| `diagnostico.py` | Validação de causas e diagnóstico estruturado |
| `procedimentos.py` | Revisões aprovadas, condições de aplicação e orientação N1 |
| `atribuicao.py` | Comparação da síntese e da coleta N2 com controles determinísticos |
| `avaliar.py` | Avaliação automática do agente N2 |
| `avaliar_auditoria.py` | Incidentes inéditos com gabarito independente |
| `avaliacao/` | Gabaritos, baseline da V0.5 e relatórios de execução |
| `comparar_avaliacoes.py` | Comparação de qualidade e desempenho com a baseline |
| `tests/` | Testes automatizados |

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes verificam migração repetível, persistência, permissões, confirmações, cancelamentos, aliases, duplicidades concorrentes, observações, auditoria, busca RAG e validação de evidências. Os testes da V0.6 exercitam os nós, o roteamento, interrupção e retomada pelo terminal, isolamento das sessões, orçamento persistente e a recuperação de uma falha entre o commit operacional e o checkpoint. Os testes usam SQLite temporário e substitutos do Ollama e do monitoramento.

## Avaliação de qualidade do agente N2

A avaliação utiliza os 20 relatos do laboratório e as respostas esperadas separadas em `avaliacao/resultados_esperados.json`. Essas respostas esperadas são conhecidas apenas pelo avaliador. O agente recebe o relato e consulta a telemetria pelas ferramentas. O modelo e as verificações de cobertura interagem com o mesmo executor auditado.

```powershell
.\.venv\Scripts\python.exe avaliar.py
```

Para executar apenas cenários selecionados:

```powershell
.\.venv\Scripts\python.exe avaliar.py --cenario CEN-001 --cenario CEN-014
```

O script prepara um banco temporário e indexa a documentação local. Em seguida, executa cada caso com o Qwen3 real no perfil de consulta e salva o progresso em JSON e CSV. Os relatórios incluem causa esperada e obtida, critérios de acerto, referências, duração, chamadas e falhas.

A taxa de acerto considera estado, causa, conjunto de serviços afetados, fundamentação, consulta RAG e limites. Falsas confirmações são medidas separadamente. A [baseline da V0.5](avaliacao/baseline_v05.json) registra a reexecução dos 20 cenários simulados e quatro reais antes da migração. Os mesmos avaliadores executam o grafo na V0.6. O script `comparar_avaliacoes.py --simulado <relatorio.json> --real <relatorio.json>` compara acertos, latência, chamadas e falhas e sinaliza regressões.

Na validação da V0.6, os 220 testes automatizados passaram; o agente obteve 24/24 acertos e zero falsas confirmações nos cenários avaliados. Consulte o [relatório da V0.6](avaliacao/RELATORIO_V06.md) para a comparação de desempenho e os testes de recuperação.

### Auditoria da V0.6.1

Os novos casos ficam separados do conjunto histórico. Para executar as regressões de fundamentação, injeção e indisponibilidade com substitutos locais e depois avaliar os seis incidentes inéditos com o Ollama, use os comandos abaixo.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_auditoria.py -q
.\.venv\Scripts\python.exe avaliar_auditoria.py --saida laboratorio/resultados/v061/auditoria
```

Os relatórios N2 registram a proposta estruturada antes da validação, a origem das evidências decisivas e a conclusão recalculada sem a síntese. A coleta determinística parte do primeiro serviço resolvido pelo modelo. Na simulação, utiliza o cenário original. No laboratório, reproduz leituras já gravadas. O controle mantém a consulta RAG registrada e identifica comparações parciais quando a leitura necessária não está disponível. Consulte a [auditoria da V0.6.1](avaliacao/RELATORIO_V061.md) para resultados, limites e comparação com a V0.6.

## Referências

- [Saídas estruturadas no Ollama](https://docs.ollama.com/capabilities/structured-outputs)
- [Tool calling do Ollama](https://docs.ollama.com/capabilities/tool-calling)
- [Embeddings no Ollama](https://docs.ollama.com/capabilities/embeddings)
- [EmbeddingGemma](https://ollama.com/library/embeddinggemma)
- [Normas vetoriais do NumPy](https://numpy.org/doc/stable/reference/generated/numpy.linalg.norm.html)
- [SQLite no Python](https://docs.python.org/3/library/sqlite3.html)
- [Índices únicos parciais do SQLite](https://www.sqlite.org/partialindex.html)
- [Transações do SQLite](https://www.sqlite.org/lang_transaction.html)
- [LangGraph — Graph API](https://docs.langchain.com/oss/python/langgraph/use-graph-api)
- [Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)
- [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
