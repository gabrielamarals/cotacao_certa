# Orquestração da V0.6

O ResolveAI utiliza um `StateGraph` local e sequencial. O Qwen3 propõe consultas e sínteses, o EmbeddingGemma fornece vetores para o RAG e as funções Python validam a execução. Os nós compartilham o contrato `EstadoGrafo` em `estado_grafo.py`. `ContextoGrafo` fornece o executor, o cliente Ollama e a função de exibição durante a execução. Essas dependências ficam fora dos checkpoints.

## Grafo de execução

O diagrama abaixo representa as arestas do grafo compilado em `grafo.py`. As linhas tracejadas são decisões condicionais, avaliadas pelo estado após cada nó.

```mermaid
graph TD
    INICIO([Início]) --> rotear
    rotear -.-> suporte_n1
    rotear -.-> investigacao_n2
    rotear -.-> responder
    suporte_n1 -.-> despachar
    suporte_n1 -.-> validar_evidencias
    investigacao_n2 -.-> investigacao_n2
    investigacao_n2 -.-> despachar
    investigacao_n2 -.-> sintese_n2
    investigacao_n2 -.-> validar_evidencias
    despachar -.-> executar_leitura
    despachar -.-> recuperar_rag
    despachar -.-> preparar_escrita
    executar_leitura -.-> validar_evidencias
    executar_leitura -.-> sintese_n2
    recuperar_rag -.-> validar_evidencias
    recuperar_rag -.-> sintese_n2
    preparar_escrita -.-> aprovar
    preparar_escrita -.-> executar_escrita
    preparar_escrita -.-> validar_evidencias
    aprovar -.-> aprovar
    aprovar -.-> executar_escrita
    aprovar -.-> validar_evidencias
    executar_escrita -.-> validar_evidencias
    validar_evidencias -.-> despachar
    validar_evidencias -.-> suporte_n1
    validar_evidencias -.-> investigacao_n2
    validar_evidencias -.-> sintese_n2
    validar_evidencias -.-> responder
    sintese_n2 -.-> validar_evidencias
    responder --> FIM([Fim])
```

Para obter o Mermaid diretamente do código, execute:

```powershell
.\.venv\Scripts\python.exe -c "from grafo import construir_grafo; from langgraph.checkpoint.memory import InMemorySaver; print(construir_grafo(InMemorySaver()).get_graph().draw_mermaid())"
```

| Nó | Responsabilidade |
| --- | --- |
| `rotear` | Seleciona N1 ou N2. No modo explícito usa a escolha do operador; no modo automático solicita classificação estruturada ao Qwen3. |
| `suporte_n1` | Interpreta o relato e o histórico, propõe chamadas nativas ou uma resposta. |
| `investigacao_n2` | Seleciona consultas de investigação com tool calling e aceita um planejamento JSON validado. |
| `despachar` | Encaminha uma chamada para a leitura, o RAG ou a preparação de escrita. |
| `executar_leitura`, `recuperar_rag` | Invocam o mesmo executor de ferramentas, registram e acumulam resultados e fontes. |
| `preparar_escrita`, `aprovar`, `executar_escrita` | Preparam uma proposta persistente, suspendem o grafo para decisão humana e aplicam o efeito autorizado em transação. |
| `validar_evidencias` | Determina a próxima consulta, rejeita referências e valida as hipóteses N2. A conclusão da escrita N1 é derivada dos resultados do backend. |
| `sintese_n2` | Solicita hipóteses e próximos passos estruturados ao mesmo modelo, seguidos de validação. |
| `responder` | Entrega o resultado validado e encerra a solicitação. |

Uma rodada pode produzir várias chamadas. A fila é processada sequencialmente. O validador pode abrir uma nova rodada de modelo e o controlador percorre as lacunas de evidência com arestas de volta ao despacho. No laboratório real, amostras antigas e falhas temporárias de monitoramento podem motivar uma nova coleta limitada por serviço e ferramenta. A síntese N2 é revalidada com o tempo atual antes de apresentar uma causa. Os catálogos de causas continuam em `diagnostico.py`.

Cada solicitação N1 admite cinco consultas ao modelo e 16 chamadas de ferramentas. O N2 admite oito consultas (uma reservada para síntese), 16 chamadas de ferramentas e um prazo de 240 segundos, persistido ao iniciar o relato. Quando o roteamento automático consulta o modelo, a classificação conta no orçamento da rota. O limite de recursão do grafo é 128 passos por execução. A tabela `solicitacoes_grafo` reserva tentativas antes do I/O para conservar os limites mesmo se um nó for repetido após uma falha. A espera pela aprovação humana N1 pode permanecer suspensa entre execuções.

## Checkpoints e sessões

O `SqliteSaver` armazena checkpoints no arquivo `<banco>.checkpoints.db` com `durability="sync"`. O LangGraph confirma o checkpoint antes de passar à etapa seguinte. O identificador da sessão é o UUID `thread_id` registrado em `threads_grafo`, vinculado ao usuário local, ao modo e à fonte de infraestrutura. O grafo confere o nome local declarado, sem autenticação empresarial; uma nova solicitação limpa as observações, os resultados e os trechos RAG anteriores, preservando o histórico N1. A associação de fonte evita misturar evidências reais e simuladas.

Uma trava exclusiva por arquivo e thread impede a execução simultânea da mesma sessão por dois processos. A trava é liberada quando a execução retorna ao terminal (inclusive após um interrupt), ou quando o processo termina. O SQLite operacional protege escritas concorrentes de sessões diferentes com transações e índices únicos. O modo e a fonte de uma sessão existente são recuperados pelo terminal.

```powershell
.\.venv\Scripts\python.exe main.py
# Copie o identificador exibido como Sessão. Depois de encerrar:
.\.venv\Scripts\python.exe main.py --thread <identificador>
```

Quando a aprovação está pendente, `Ctrl+C` deixa a sessão disponível para retomada. Uma falha inesperada em um nó também permite reabrir a execução a partir do checkpoint. Na retomada, a interface confirma a propriedade da sessão e exige o identificador da operação pendente e uma decisão booleana. Os dados de permissão vêm do contexto de execução atual.

Os checkpoints e seus arquivos de trava são locais e ignorados pelo Git. O aplicativo usa o LangGraph sem um servidor externo; tracing do LangSmith é desativado durante a execução. O estado é serializável e pode conter conversas e resultados de ferramentas, portanto deve receber a mesma proteção de acesso local que o banco de incidentes. A autorização é a do laboratório local, baseada no usuário do sistema e no perfil configurado no terminal. Em sessões longas, o histórico persistido cresce conforme os checkpoints são acumulados.

## Fluxo idempotente de escrita

O arquivo `escritas.py` utiliza as validações de `tools.py` e `incidentes.py`. Uma proposta é identificada por SHA-256 da thread, solicitação, ferramenta e argumentos normalizados. Em uma transação curta, a preparação grava a proposta imutável e os eventos `solicitada` e `proposta`, sem gravar o incidente. O nó `aprovar` consulta a decisão persistida, chama `interrupt()` se ela estiver pendente e grava uma decisão explícita por meio de `Command(resume=...)`. A confirmação e a execução são nós distintos. A decisão recusada é definitiva para a mesma proposta na solicitação.

```mermaid
sequenceDiagram
    participant G as Grafo
    participant S as SQLite operacional
    participant H as Humano
    G->>S: Preparar proposta e auditar
    G->>H: interrupt com proposta e ID
    H-->>G: Command resume com decisão
    G->>S: Persistir decisão
    alt Aprovação
        G->>S: BEGIN IMMEDIATE, conferir permissão e dados
        G->>S: Inserir incidente, resultado e auditoria
        S-->>G: COMMIT e resultado
        Note over G,S: Se o processo cair aqui, replay lê o resultado persistido
        G->>G: Salvar checkpoint da etapa
    else Recusa
        S-->>G: Resultado de cancelamento
    end
```

O nó de escrita verifica o nome local, o perfil, a solicitação e a decisão registrada. A preparação é refeita dentro de `BEGIN IMMEDIATE` e comparada com os dados aprovados. O resultado original, a mutação e o evento de sucesso são uma unidade atômica. Um replay recupera esse resultado, mesmo que a gravação tenha sido confirmada antes da queda do processo. Uma autorização revogada encerra a proposta do próprio usuário. Em falha de integridade ou de auditoria, a transação é desfeita. Os testes de integração injetam uma exceção e também encerram abruptamente um subprocesso após o commit e antes do checkpoint. Ao reabrir uma nova instância, verificam a existência de um único efeito e um único evento de sucesso.

As funções públicas síncronas de `agent.py` e `investigacao.py` são adaptadores do grafo. O `ExecutorFerramentas.executar` mantém a confirmação síncrona para operações Python diretas com o mesmo mecanismo de escrita persistente e a proteção de duplicidade existente. As consultas N2 continuam restritas à leitura, incluindo quando o modelo propõe indevidamente uma ferramenta de escrita.

## Fundamentação da V0.6.1

A recuperação no grafo valida a revisão, o texto e os metadados antes de disponibilizar trechos. Histórico de buscas anteriores é reduzido aos identificadores revisados disponíveis na solicitação atual. O nó `validar_evidencias` confere a seleção de um procedimento N1 contra o relato e as consultas operacionais, incluindo o estado do serviço. O código compõe o texto final. A validação N2 compara todas as medições mais recentes de cada indicador e mantém hipóteses conflitantes inconclusivas. A [auditoria](avaliacao/RELATORIO_V061.md) detalha a atribuição de resultados.

## Avaliação

A baseline [V0.5](avaliacao/baseline_v05.json) foi registrada no commit anterior à migração. A comparação usa os mesmos modelos, relatos, gabaritos, ferramentas e regras de confirmação. Os testes unitários e de integração usam SQLite temporário, além de modelos e transportes falsos; os avaliadores reais usam Ollama e, no caso da infraestrutura real, o Docker local com restauração ao final.

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe avaliar.py --saida laboratorio/resultados/v06/simulado
.\.venv\Scripts\python.exe avaliar_lab.py --saida laboratorio/resultados/v06/real
.\.venv\Scripts\python.exe comparar_avaliacoes.py --simulado <arquivo-simulado.json> --real <arquivo-real.json>
```

Referências: [Graph API](https://docs.langchain.com/oss/python/langgraph/use-graph-api), [checkpoints](https://docs.langchain.com/oss/python/langgraph/checkpointers) e [interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).
