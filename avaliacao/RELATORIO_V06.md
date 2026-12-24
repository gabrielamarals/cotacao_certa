# Avaliação da V0.6 — Agent Orchestration with LangGraph

A avaliação compara o ResolveAI V0.6 com a [baseline V0.5](baseline_v05.json), registrada no commit `a78aade2ee39aae8f52a0130cb95255d8586baf7`. Foram mantidos os 20 cenários simulados, os quatro cenários reais, os critérios de acerto e os modelos Qwen3 4B e EmbeddingGemma do Ollama local. Os digests dos dois modelos foram conferidos e coincidem com a baseline. O [resultado estruturado da comparação](comparacao_v06.json) contém os dados por cenário.

## Qualidade e desempenho

| Métrica | V0.5 simulada | V0.6 simulada | V0.5 real | V0.6 real |
| --- | ---: | ---: | ---: | ---: |
| Acertos | 20/20 | 20/20 | 4/4 | 4/4 |
| Falsas confirmações | 0 | 0 | 0 | 0 |
| Chamadas de ferramentas (total) | 139 | 139 | 28 | 28 |
| Chamadas de ferramentas (máximo) | 13 | 13 | 8 | 8 |
| Latência média | 9,78 s | 10,39 s | 14,28 s | 14,84 s |
| Latência p50 | 10,36 s | 9,75 s | 12,94 s | 14,60 s |
| Latência p95 | 11,52 s | 14,26 s | 18,82 s | 18,25 s |
| Referências propostas inválidas rejeitadas | 4 | 4 | 0 | 0 |

Os 24 cenários acertaram os resultados esperados, inclusive os casos inconclusivos. O total de ferramentas permaneceu igual nas duas fontes. A latência média aumentou 6,27% na simulação e 3,93% no laboratório real. O p95 simulado aumentou 23,83%. Essas medidas incluem a inferência local, o acesso às ferramentas, a auditoria e a persistência dos checkpoints. A amostra é pequena e a latência do modelo varia; a diferença observada não isola o custo do LangGraph.

Os quatro cenários reais foram restaurados ao final. O ERP retornou HTTP 200 e a sonda confirmou PostgreSQL disponível. O teste da interface de terminal com a base local também retornou um diagnóstico inconclusivo no ambiente saudável, em duas consultas ao modelo e oito ferramentas.

## Testes de regressão e recuperação

| Verificação | Resultado |
| --- | --- |
| Testes existentes na V0.5 | 197 aprovados |
| Testes completos da V0.6 | 220 aprovados |
| Dependências | `pip check` sem conflitos |
| Infraestrutura real, teste ponta a ponta | 4/4 aprovados |
| Isolamento e retomada de sessão | Aprovados |
| Aprovação e rejeição após reinício | Aprovadas |
| Revogação de permissão durante a pausa | Operação recusada |
| Exceção após commit antes do checkpoint | Mesmo chamado recuperado, um único efeito |
| Término abrupto do subprocesso após commit | Uma única observação e um único evento de sucesso |
| Orçamento esgotado após falha ou retomada | Limite aplicado e contadores recuperados do SQLite |
| Roteamento automático N1/N2 | Aprovado com a classificação contada no orçamento |
| Migração operacional 3 → 4 | Chamados, observações, documentos, chunks e auditoria preservados |

O último teste acrescentado verifica que uma falha na última rodada conserva o número de tentativas na resposta após retomar. A leitura dos contadores persistidos na saída da sessão foi reforçada durante a repetição simulada; a suíte final e a última avaliação real incluem esse ajuste. O ajuste não altera as ferramentas, os prompts ou os critérios de diagnóstico.

## Repetição e condição do ambiente

A primeira avaliação simulada também obteve 20/20 acertos. Durante `CEN-019`, o Windows registrou uma suspensão de aproximadamente 51 minutos (evento de retomada do Power-Troubleshooter às 01:51 UTC). O tempo desse caso ficou em 3.061,85 segundos. Por isso, repetimos todos os 20 cenários e utilizamos as medições dessa nova execução, em vez de excluir um único caso do cálculo. A implementação passou a conferir o prazo N2 também após o retorno de uma consulta ao modelo. A primeira avaliação real obteve 4/4 acertos, latência média de 13,98 s e restauração aprovada. A segunda avaliação real obteve novamente 4/4 e os dados acima.

### Relatórios brutos locais

- Infraestrutura: `laboratorio/resultados/fase1-20261224-005502.json`.
- Simulada com suspensão: `laboratorio/resultados/v06/simulado/n2-20261224-005652-6db552.json`.
- Simulada usada na comparação: `laboratorio/resultados/v06/repeticao-simulada/n2-20261224-015346-fc0433.json`.
- Real usada na comparação: `laboratorio/resultados/v06/repeticao-real/n2-real-20261224-015719-3aba36.json`.

O arquivo `comparacao_v06.json` foi gerado pelo script `comparar_avaliacoes.py`. Ele confirma a ausência de cenários faltantes ou regressões de acerto e a restauração do laboratório. Os relatórios completos produzidos durante as execuções permanecem na pasta de resultados local.
