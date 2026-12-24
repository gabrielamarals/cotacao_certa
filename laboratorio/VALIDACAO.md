# Validação da V0.5 — 23/12/2026

## Fase 1 — infraestrutura

| Verificação | Resultado |
| --- | --- |
| Suíte anterior | 170 testes aprovados |
| Suíte completa com laboratório | 187 testes aprovados |
| Dependências Python | OK (`pip check`) |
| Docker Compose | Configuração aceita pelo CLI; quatro serviços reconhecidos |
| Execução com containers | Quatro serviços funcionando no Docker Desktop |
| Cenários ponta a ponta | 4 de 4 aprovados |
| Restauração | ERP e PostgreSQL saudáveis após a última falha |

A tentativa inicial de instalação do Docker Desktop falhou porque o recurso Windows Virtual Machine Platform estava desativado. O WSL 3.0.5 e o Docker Desktop 4.103.0 foram instalados com sucesso, com Docker CLI 29.10.2 e Compose v5.8.1. Após a reinicialização, os containers Linux foram iniciados no contexto `desktop-linux` e a verificação ponta a ponta foi concluída.

## Resultados em infraestrutura real

| Cenário | HTTP em `/pedidos` | Latência mediana | Readiness | Banco (sonda) | Logs de pedidos |
| --- | ---: | ---: | ---: | --- | ---: |
| Normal | 200 | 14,26 ms | 200 | Disponível | 9 |
| Banco indisponível | 503 | 3.983,87 ms | 503 | Indisponível | 10 |
| Latência | 200 | 814,06 ms | 200 | Disponível | 10 |
| Erro HTTP | 500 | 14,89 ms | 200 | Disponível | 9 |

Em todos os cenários, o liveness do ERP respondeu 200, os oito pedidos de teste produziram o código HTTP esperado e o Prometheus coletou com sucesso as métricas do ERP e do observador. Os contadores e os logs corroboraram as falhas provocadas. Na restauração final, o ERP voltou a responder 200 e a sonda independente confirmou que o PostgreSQL estava disponível.

Na primeira execução real, a sonda HTTP do observador expirou após três segundos, enquanto o ERP levou aproximadamente quatro segundos para retornar o erro 503 durante a indisponibilidade do banco. O timeout da sonda foi ajustado para sete segundos, preservando um limite definido. Os 187 testes Python voltaram a passar e a segunda execução ponta a ponta aprovou todos os cenários.

O relatório completo da execução aprovada foi salvo localmente em `resultados/fase1-20261223-233138.json`.

## Isolamento e consumo

- Somente as portas do ERP (18080) e do observador (18081) foram publicadas, ambas em `127.0.0.1`. PostgreSQL e Prometheus permaneceram na rede privada.
- A inspeção dos containers confirmou os limites individuais de memória, a montagem dos logs somente para leitura no observador e a ausência do Docker Socket nas montagens.
- A consulta de permissões ao PostgreSQL confirmou que `erp_reader` pode consultar pedidos e que `monitor_reader` não tem acesso à tabela. Ambos os usuários não possuem permissões de inserção, atualização, exclusão, superusuário, criação de banco ou criação de papéis.
- A tentativa de `POST /logs` no observador recebeu HTTP 405.
- Em uma medição após a restauração, os quatro containers consumiam aproximadamente 143 MiB de memória (ERP 45,68 MiB; observador 50,23 MiB; PostgreSQL 14,83 MiB; Prometheus 32,30 MiB). O total exclui o consumo adicional do Docker Desktop e do WSL.

## Fase 2 — investigação com Ollama e evidências reais

O agente foi avaliado com Qwen3 4B e EmbeddingGemma locais, um banco SQLite temporário com a documentação indexada e o perfil de consulta. O avaliador usou o mesmo relato nos quatro cenários. Cada condição foi verificada pelas sondas independentes e pelo Prometheus antes de iniciar a investigação. A falha provocada e o resultado esperado permaneceram no avaliador.

| Falha provocada | Diagnóstico obtido | Serviços afetados | Ferramentas | Tempo |
| --- | --- | --- | ---: | ---: |
| Nenhuma | Impacto atual não confirmado; causa inconclusiva | Nenhum | 8 | 17,85 s |
| PostgreSQL indisponível | `banco_erp_indisponivel` | ERP e PostgreSQL | 8 | 13,56 s |
| Latência no processamento | `processamento_lento_erp` | ERP | 6 | 10,80 s |
| HTTP 500 | `erro_http_erp` | ERP | 6 | 14,78 s |

Todos os quatro diagnósticos coincidiram com os resultados esperados. A taxa de acerto foi 100% nesta amostra, com zero falsas confirmações, nenhuma falha registrada, latência média de 14,25 s, p95 de 17,39 s e 28 chamadas de ferramentas. Cada investigação usou duas rodadas do modelo, consultou o cadastro local de chamados e recuperou três trechos de documentação. As confirmações citam IDs de logs, métricas e estados observados, e a causa do banco também cita a dependência ERP → PostgreSQL.

As regras da fase 2 utilizam evidências de até 60 segundos, correlação temporal de até 30 segundos e estado HTTP compatível com a causa proposta. A execução final foi realizada depois de reforçar esses limites, distinguir os horários das sondas e das consultas agregadas e validar o componente associado à hipótese. As duas execuções anteriores também obtiveram 4/4 acertos.

| Verificação final | Resultado |
| --- | --- |
| Testes automatizados sem Ollama ou Docker | 197 aprovados (1 aviso de depreciação do TestClient do Starlette) |
| Dependências Python | OK (`pip check`) |
| Testes ponta a ponta da infraestrutura após a integração | 4/4 aprovados |
| Avaliação N2 real | 4/4 acertos |
| Restauração | Aprovada; ERP HTTP 200 e PostgreSQL disponível |

A interface `main.py --modo n2 --infraestrutura real` foi testada com a base SQLite de uso local depois de atualizar os embeddings (quatro documentos, 16 chunks, 768 dimensões). Consultou o chamado existente, recuperou três trechos de documentação e manteve a causa inconclusiva com o laboratório saudável. As hipóteses do ambiente real também foram limitadas ao componente compatível com o catálogo de causas e o terminal passou a exibir a fonte da evidência.

Relatórios gerados localmente em `resultados/`: `fase1-20261223-235503.json` e `n2-real-20261224-000017-64c236.json` (com CSV correspondente para a avaliação N2, horário UTC).

O laboratório permanece ligado, saudável e em modo normal. A taxa de acerto refere-se aos quatro cenários controlados. O monitoramento real nesta versão cobre ERP e PostgreSQL.
