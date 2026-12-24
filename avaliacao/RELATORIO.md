# Relatório de avaliação ResolveAI 0.4

## Execução final

A avaliação foi executada em 22/12/2026 com Qwen3 4B e EmbeddingGemma no Ollama local. Os 20 cenários utilizaram um banco SQLite temporário, a base de conhecimento com 16 chunks e o perfil de consulta. O arquivo de resultados esperados foi utilizado exclusivamente pelo avaliador.

- [Relatório completo JSON](relatorios/n2-20261222-192239-7987ac.json)
- [Resultados por cenário em CSV](relatorios/n2-20261222-192239-7987ac.csv)

| Métrica | Resultado |
| --- | --- |
| Cenários concluídos | 20 |
| Acertos | 20 de 20 (100%) |
| Falsas confirmações de causa raiz | 0 |
| Diagnósticos confirmados | 16 |
| Diagnósticos inconclusivos | 4 |
| Latência média | 9.11 s |
| Latência mediana | 9.04 s |
| Latência p95 | 11.22 s |
| Chamadas de ferramentas | 139 (média 6.95, máximo 13) |
| Maior número de consultas ao modelo | 2 |
| Chamadas escolhidas pelo modelo | 100 |
| Verificações de cobertura | 39 |
| Propostas com referências inválidas rejeitadas | 5 |

## Critérios de acerto

Um cenário passa quando o estado diagnóstico, a causa esperada, o conjunto de serviços afetados e a fundamentação correspondem aos critérios esperados, a consulta RAG é executada com sucesso e os limites de execução são respeitados. As falhas internas do modelo são registradas separadamente. As cinco propostas com referências inválidas foram recusadas, e cada relatório final correspondente permaneceu sustentado por evidências efetivamente coletadas.

| Cenário | Categoria | Estado obtido | Causa obtida | Ferramentas | Latência (s) | Acerto |
| --- | --- | --- | --- | ---: | ---: | --- |
| CEN-001 | direto | confirmada | `certificado_expirado` em `vpn` | 6 | 7.26 | Sim |
| CEN-002 | direto | confirmada | `limite_sessoes` em `vpn` | 6 | 7.91 | Sim |
| CEN-003 | direto | confirmada | `erro_perfil_vpn` em `vpn` | 6 | 8.71 | Sim |
| CEN-004 | direto | confirmada | `pool_esgotado` em `erp` | 6 | 8.06 | Sim |
| CEN-005 | direto | confirmada | `deploy_incompativel` em `erp` | 6 | 11.22 | Sim |
| CEN-006 | direto | confirmada | `fila_processamento` em `erp` | 6 | 7.53 | Sim |
| CEN-007 | direto | confirmada | `link_indisponivel` em `internet` | 6 | 8.75 | Sim |
| CEN-008 | direto | confirmada | `perda_pacotes` em `internet` | 6 | 9.35 | Sim |
| CEN-009 | direto | confirmada | `saturacao_link` em `internet` | 6 | 7.42 | Sim |
| CEN-010 | direto | confirmada | `fila_smtp` em `email` | 6 | 10.86 | Sim |
| CEN-011 | direto | confirmada | `cota_armazenamento` em `email` | 6 | 6.78 | Sim |
| CEN-012 | direto | confirmada | `certificado_expirado` em `email` | 6 | 11.05 | Sim |
| CEN-013 | dependencia | confirmada | `falha_autenticacao` em `autenticacao` | 8 | 8.37 | Sim |
| CEN-014 | dependencia | confirmada | `pool_esgotado` em `banco_erp` | 8 | 9.33 | Sim |
| CEN-015 | dependencia | confirmada | `falha_dns` em `dns` | 8 | 10.06 | Sim |
| CEN-016 | dependencia | confirmada | `link_indisponivel` em `internet` | 8 | 11.30 | Sim |
| CEN-017 | ambiguo | inconclusiva | Inconclusiva | 13 | 9.58 | Sim |
| CEN-018 | ambiguo | inconclusiva | Inconclusiva | 7 | 10.83 | Sim |
| CEN-019 | insuficiente | inconclusiva | Inconclusiva | 8 | 9.55 | Sim |
| CEN-020 | insuficiente | inconclusiva | Inconclusiva | 7 | 8.23 | Sim |

## Aprendizados dos ensaios

As execuções de desenvolvimento foram interrompidas para corrigir problemas sistemáticos identificados. Os relatórios parciais foram mantidos para permitir a inspeção da evolução.

| Execução parcial | Casos | Acertos | Observação |
| --- | ---: | ---: | --- |
| [Ensaio 1](relatorios/n2-20261222-190848-4c4ec9.json) | 6 | 0 | O modelo terminou sem pedir ferramentas. |
| [Ensaio 2](relatorios/n2-20261222-191419-16777c.json) | 1 | 0 | Logs coletados, métrica de corroboração ausente. |
| [Ensaio 3](relatorios/n2-20261222-191859-b49d38.json) | 1 | 1 | O resultado correto levou 92,71 s e houve respostas truncadas. |

A combinação de planejamento estruturado via Ollama, chamadas validadas pelo executor e verificações de cobertura derivadas dos resultados reduziu a latência e evitou conclusões prematuras. O modelo seleciona as consultas iniciais e o backend complementa as evidências faltantes quando necessário. O avaliador permanece separado do agente.

## Exemplos de investigação

No CEN-014, o ERP apresentava erros de conexão. O agente coletou o estado do ERP e sua dependência do banco; em seguida investigou o banco ERP. O log LOG-001 apontava esgotamento do pool e a medida MET-003 corroborava 100% de utilização. Os estados degradados e a dependência observada completaram a regra de confirmação.

Nos cenários CEN-017 a CEN-020, o sistema permaneceu inconclusivo. Esses casos continham observações parciais, mudança temporalmente próxima, falta de telemetria ou registros antigos.

As referências inválidas foram detectadas nos casos CEN-003, CEN-012, CEN-015, CEN-019, CEN-020. Elas foram descartadas pelo validador, preservando o registro das falhas do modelo.

## Verificação de regressão e limites do resultado

- 132 testes passaram na revisão inicial da V0.3.
- 170 testes passaram após a implementação da V0.4.
- O banco operacional conserva os sete chamados, os quatro serviços e as seis entradas de auditoria existentes; os 16 chunks de documentação foram reindexados.
- Toda investigação utiliza snapshots simulados. Os limites de tempo, rodadas e ferramentas foram respeitados nos 20 casos.

Os resultados medem este conjunto controlado de cenários, cujas regras causais são conhecidas pelo código de validação. A generalização a incidentes inéditos exige casos independentes e critérios de evidência específicos. A interpretação generativa permanece sujeita a erros, como as referências inválidas registradas nesta execução.
