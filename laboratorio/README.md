# ResolveAI V0.5 — Live Infrastructure Lab

Laboratório com ERP fictício em FastAPI, PostgreSQL, Prometheus e um observador somente de leitura. As falhas são provocadas deliberadamente dentro dos containers ou do processamento da aplicação. As requisições, conexões, logs e métricas são medidos durante a execução e podem ser consultados pelo agente ResolveAI no modo N2 real.

## Componentes

| Serviço | Função | Limite de RAM |
| --- | --- | ---: |
| `erp` | API HTTP e instrumentação | 256 MiB |
| `postgres` | Pedidos fictícios persistentes | 512 MiB |
| `prometheus` | Coleta de métricas a cada 5 segundos | 384 MiB |
| `observador` | Sondas independentes e consultas de telemetria | 192 MiB |

Os limites somam 1.344 MiB. Docker Desktop e WSL utilizam memória adicional. As cargas dos containers são limitadas à CPU, e o Ollama permanece no Windows. A rede privativa conecta os serviços internos. Somente as APIs ERP e observador publicam portas no loopback `127.0.0.1`.

Os dados do PostgreSQL, os logs e as séries temporais usam volumes do projeto Compose `resolveai-v05`. O log JSONL tem rotação e o Prometheus mantém até seis horas de amostras, com limite de retenção por tamanho. A conta do ERP possui permissão para consultar pedidos. A conta da sonda possui permissão para estabelecer conexão e executar `SELECT 1`.

## Pré-requisitos

Docker Desktop iniciado e WSL 2 operacional no Windows, usando containers Linux. A instalação oficial está descrita em [Docker Desktop para Windows](https://docs.docker.com/desktop/setup/install/windows-install/) e [WSL](https://learn.microsoft.com/en-us/windows/wsl/install). As portas TCP locais 18080 e 18081 devem estar disponíveis.

Todos os comandos a seguir partem da raiz do repositório ResolveAI, utilizando o ambiente virtual existente.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

## Iniciar e consultar o laboratório

```powershell
.\.venv\Scripts\python.exe -m laboratorio.operar iniciar
.\.venv\Scripts\python.exe -m laboratorio.operar estado
```

A primeira execução baixa as imagens oficiais e constrói a imagem Python. O operador verifica se o contexto Docker é local, se utiliza containers Linux e se containers com o mesmo nome de projeto têm origem neste arquivo Compose. A inicialização retorna após o ERP e sondas ficarem saudáveis.

| URL local | Informação |
| --- | --- |
| `http://127.0.0.1:18080/pedidos` | Pedidos lidos do PostgreSQL |
| `http://127.0.0.1:18080/health/live` | Estado do processo ERP |
| `http://127.0.0.1:18080/health/ready` | Disponibilidade da conexão ao banco |
| `http://127.0.0.1:18080/metrics` | Métricas instrumentadas no ERP |
| `http://127.0.0.1:18081/estado` | Estado observado independentemente |
| `http://127.0.0.1:18081/logs?limite=20` | Últimos eventos JSON de aplicação |
| `http://127.0.0.1:18081/metricas?janela=30` | Medidas reais consultadas no Prometheus |

Por exemplo, no PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:18080/pedidos
Invoke-RestMethod http://127.0.0.1:18081/estado
Invoke-RestMethod 'http://127.0.0.1:18081/logs?limite=10'
Invoke-RestMethod 'http://127.0.0.1:18081/metricas?janela=30'
```

## Como as medições são produzidas

Cada requisição recebe um identificador e registra horário UTC, rota, código HTTP e duração medida. As falhas reais de operações SQL geram eventos próprios, sem salvar credenciais ou mensagens brutas das exceções.

Um contador Prometheus acumula requisições por código HTTP. Histogramas medem as durações e permitem calcular o percentil 95 usando `histogram_quantile`. A interface do observador consulta um catálogo fixo de expressões PromQL com janelas de 15 a 300 segundos. Ausência de amostra e valores não finitos são representados como `null`. Uma expressão `increase` estima o crescimento do contador no intervalo.

O observador usa uma conexão própria para verificar o PostgreSQL e faz requisições periódicas ao ERP. Assim, ele pode comunicar a disponibilidade do banco independentemente da mensagem registrada pelo ERP. Os horários das sondas são expostos; amostras com mais de 20 segundos deixam o estado como `sem_dados`. A métrica `up` do Prometheus indica sucesso da coleta do endpoint de métricas.

## Provocar e restaurar falhas

O operador sempre restaura a operação normal e consulta o projeto específico antes de provocar uma falha. A API lê o arquivo `controle/falha.json` por uma montagem somente de leitura. Esse arquivo é alterado apenas pelo operador, que não precisa modificar o código ou o servidor Windows.

| Comando | Resultado esperado |
| --- | --- |
| `falha banco` | Apenas o PostgreSQL do laboratório é interrompido; ERP permanece vivo, readiness e pedidos respondem 503 |
| `falha latencia` | O processamento do ERP aguarda 0,8 segundos, produzindo latência mensurável |
| `falha erro_http` | A API retorna HTTP 500 com banco disponível |
| `restaurar` | Modo normal, PostgreSQL iniciado, sondas e pedidos saudáveis |
| `parar` | Containers do projeto parados, com volumes preservados |

```powershell
.\.venv\Scripts\python.exe -m laboratorio.operar falha banco
.\.venv\Scripts\python.exe -m laboratorio.operar restaurar
.\.venv\Scripts\python.exe -m laboratorio.operar falha latencia
.\.venv\Scripts\python.exe -m laboratorio.operar restaurar
.\.venv\Scripts\python.exe -m laboratorio.operar falha erro_http
.\.venv\Scripts\python.exe -m laboratorio.operar restaurar
.\.venv\Scripts\python.exe -m laboratorio.operar parar
```

## Verificação automatizada

Testes unitários independentes do Docker, com substitutos de banco e HTTP:

```powershell
.\.venv\Scripts\python.exe -m pytest laboratorio/tests -q
```

Suíte completa, incluindo a V0.4:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Após iniciar o laboratório, execute os testes com containers reais:

```powershell
.\.venv\Scripts\python.exe -m laboratorio.testar_lab
```

O teste executa o cenário normal e as três falhas, coleta respostas HTTP, latência, health checks, logs e métricas reais, e salva um relatório JSON em `laboratorio/resultados/`. Ele aguarda amostras posteriores ao início do cenário, verifica o crescimento dos contadores apropriados e tenta restaurar o laboratório mesmo se uma verificação falhar. Um cenário aprovado deve conter sinais independentes consistentes com a falha provocada.

A primeira validação completa na máquina de desenvolvimento está registrada em [VALIDACAO.md](VALIDACAO.md), com as medições reais dos quatro cenários e a verificação de isolamento.

## Integração com a investigação N2

Após indexar os documentos e iniciar o laboratório, execute o agente com a fonte real:

```powershell
.\.venv\Scripts\python.exe indexar_documentos.py
.\.venv\Scripts\python.exe main.py --modo n2 --infraestrutura real
```

O adaptador HTTP do agente consulta `/estado`, `/logs` e `/metricas` e transforma as respostas em evidências identificáveis, com horários e fontes. A topologia ERP → PostgreSQL é obtida da configuração conhecida do laboratório. Chamados do cadastro SQLite e manuais RAG são contexto; o histórico real de implantações e incidentes ainda não possui uma fonte de dados. O agente recebe exclusivamente as ferramentas de leitura autorizadas.

| Hipótese | Evidências exigidas |
| --- | --- |
| PostgreSQL indisponível | Log real `DB_OPERATION_FAILED`, sonda PostgreSQL igual a zero e estado indisponível, com dependência observada para explicar o ERP |
| Processamento lento | Log `APPLICATION_PROCESSING_SLOW` medido no ERP, sonda HTTP de pelo menos 0,7 segundo, HTTP 200 degradado pela latência e banco disponível |
| Erro interno no ERP | Log `HTTP_INTERNAL_ERROR`, sonda HTTP igual a 500, estado ERP degradado com HTTP 500 e banco disponível |

Logs e métricas precisam vir de fontes distintas e estar correlacionados em até 30 segundos. Evidências acima de 60 segundos são descartadas na confirmação ao concluir o diagnóstico. Sondas sem amostra recente, falhas de coleta e sinais contraditórios podem tornar uma investigação inconclusiva. O agente identifica o problema demonstrável no laboratório, sem inferir detalhes internos que não foram observados.

Para comparar os diagnósticos do modelo com falhas provocadas pelo operador, execute:

```powershell
.\.venv\Scripts\python.exe avaliar_lab.py
```

O avaliador usa um SQLite temporário isolado, o Ollama instalado no Windows e o mesmo relato neutro para todos os cenários. O gabarito fica no avaliador e não é fornecido ao agente. Os relatórios JSON e CSV são salvos em `laboratorio/resultados/`. No fim, o cenário saudável é restaurado e verificado.

## Isolamento

As operações Docker ficam no script `operar.py`, destinado ao operador. Os containers usam portas locais, volumes e rede próprios. O observador só disponibiliza endpoints de leitura, lê exclusivamente arquivos de log conhecidos e executa um catálogo limitado de consultas PromQL. O arquivo de controle de falhas fica montado apenas no ERP. As credenciais PostgreSQL são valores fictícios específicos deste laboratório.

Referências técnicas:

- [Docker Compose](https://docs.docker.com/compose/)
- [Health checks e ordem de inicialização](https://docs.docker.com/compose/how-tos/startup-order/)
- [API de consulta do Prometheus](https://prometheus.io/docs/prometheus/latest/querying/api/)
- [Histogramas e percentis do Prometheus](https://prometheus.io/docs/practices/histograms/)
