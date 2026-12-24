# ResolveAI V0.7 — Relatório técnico da integração MCP

## Escopo e metodologia

Base de código: commit `acf76992c39ca06fdac84c314a5365363349e56c` (V0.6.1).
Antes da implementação, a suíte foi executada com as dependências do projeto:
**251 testes aprovados**, sem falhas. Após a integração: **274 aprovados**
(23 novos), sem falhas. Uma advertência de depreciação do plugin AnyIO/pytest
foi observada nas duas versões. O ambiente de testes Linux não possui Docker
ou Ollama em execução; a suíte não necessita desses serviços.

O benchmark `avaliacao_mcp.py` executa duas investigações completas para
cada uma das quatro condições, com a mesma amostra HTTP obtida de uma
fixture em loopback, modelo/embeddings fixos, bancos temporários e o mesmo
grafo. O comparador direto usa o adaptador HTTP preservado da V0.6.1 no
grafo atual (refatoração da consulta de dependências, sem alteração do seu
contrato). No MCP, cada consulta usa um subprocesso real do SDK Python,
initialize/list_tools/call_tool e a implementação real do servidor. Somente
a fonte HTTP e a inferência são controladas. A latência é o tempo total
da investigação, incluindo ferramentas e checkpoints, não tempo puro de RPC.

Critérios: classificação/causa/impacto esperados, paridade de evidências
(incluindo valores; exclui-se o horário de geração da aresta de topologia),
fundamentação das causas por status, log e métrica, recuperação RAG, ausência
de falhas e respeito aos limites do grafo.

## Resultados medidos

| Caso | HTTP direto (ms) | MCP (ms) | Diagnóstico esperado e obtido |
| --- | ---: | ---: | --- |
| Normal | 57,18 | 1.925,82 | Inconclusivo, sem causa confirmada |
| Banco indisponível | 46,38 | 2.480,28 | banco_erp_indisponivel |
| Latência | 36,85 | 1.715,00 | processamento_lento_erp |
| Erro HTTP | 36,35 | 1.595,77 | erro_http_erp |
| Média | 44,19 | 1.929,22 | 4/4 em ambos os transportes |

Diferença média: aproximadamente 1,89 s, dominada pelo custo de inicialização
e descoberta do subprocesso a cada chamada. O teste é pequeno, uma repetição
por caso, e não sustenta estimativas de p95, capacidade de produção ou
comparação direta com os tempos Ollama/Docker históricos da V0.6.1.
O relatório completo, com chamadas, evidências e auditoria, está em
[`comparacao_v07_mcp.json`](comparacao_v07_mcp.json).

## Demonstração: banco indisponível

1. O modelo fixo pede status do ERP: a observação contém HTTP 503.
2. A consulta de dependências obtém os estados por MCP: banco indisponível
   e ERP instável.
3. A coleta pede logs e métricas de ambos os serviços. O evento
   DB_OPERATION_FAILED e a métrica sonda_postgres_up = 0 são associados
   ao status atual indisponível.
4. Recupera documentação revisada e consulta os chamados locais.
5. O validador confirma `banco_erp_indisponivel`, com ambos os serviços
   afetados. As oito chamadas são auditadas com fonte `LAB-REAL-MCP`.
   A auditoria inclui evidências e duração; nenhuma escrita foi proposta.

A classe MCP não possui caminho alternativo de consulta HTTP direta.
A descoberta exige exatamente as três ferramentas, esquemas esperados,
declarações de leitura e servidor identificado. Argumentos e respostas
são validados, e falhas não ingressam na coleta como evidências. O código
reutiliza o limite temporal do grafo e usa cancelamento AnyIO para o
encerramento do subprocesso inclusive em caso de servidor travado.

## Limitações e validação seguinte

- Não foi executado o laboratório Docker/PostgreSQL/Prometheus real com
  o Qwen3 nesta máquina, nem a integração no Windows. Os valores acima
  não são um benchmark de inferência real.
- O servidor stdio é local, acionado pelo processo do ResolveAI. A identidade
  do servidor e os schemas são verificações de contrato, não autenticação
  criptográfica nem garantia da veracidade de um servidor comprometido.
  Não há autorização empresarial por identidade remota. Chamadas de outros
  hosts MCP não passam pelo registro de auditoria do ResolveAI.
- O processo por consulta simplifica o isolamento, mas custa latência; uma
  sessão persistente por investigação é candidato a otimização futura.
  O teste de timeout verifica a rejeição e limpeza em Linux; agendamento do
  sistema operacional e cleanup no Windows podem adicionar variação.
- O teste real recomendado antes de declarar a versão validada no laboratório
  é rodar `avaliar_lab.py --transporte local` e
  `avaliar_lab.py --transporte mcp`, com Docker e Ollama locais, comparar
  acertos, falsos positivos, latência e restauração da infraestrutura.
