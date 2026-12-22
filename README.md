# ResolveAI 0.2

Agente de suporte técnico N1 e gerenciamento de incidentes da empresa fictícia Horizonte. Usa Python, SQLite e o modelo local `qwen3:4b` por meio do SDK oficial do Ollama.

## Executar no Windows

Na pasta do projeto, crie o ambiente virtual e instale as dependências se ainda não estiverem disponíveis.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Abra o Ollama e confirme a disponibilidade do modelo com `ollama list`. Se necessário, use `ollama pull qwen3:4b`.

```powershell
.\.venv\Scripts\python.exe main.py
```

A inicialização cria `resolveai.db` na pasta do projeto e importa os dados iniciais uma única vez. O perfil padrão do terminal é `operador_n1` para exercícios de gerenciamento de incidentes.

Para iniciar uma sessão com acesso somente de leitura:

```powershell
.\.venv\Scripts\python.exe main.py --perfil consulta
```

Para experimentar em um banco separado:

```powershell
.\.venv\Scripts\python.exe main.py --banco .\teste-resolveai.db
```

Digite `sair` para encerrar. A conversa é mantida em memória enquanto o terminal permanece aberto, permitindo responder a perguntas de esclarecimento.

## Exemplos de solicitações

- `Minha VPN não conecta. Existe alguma ocorrência aberta?`
- `O ERP está operacional?`
- `Consulte o chamado CH-1002 e suas observações.`
- `Abra um chamado de prioridade média para falha de acesso individual ao ERP. Estou recebendo um erro ao fazer login.`
- `Adicione ao chamado CH-1002 a observação de que a conexão caiu novamente.`

O terminal exibe as chamadas de ferramentas, seus resultados e a resposta gerada pelo modelo.

## SQLite e persistência

O banco possui cinco tabelas.

| Tabela | Finalidade |
| --- | --- |
| `servicos` | Status e detalhes de cada serviço corporativo |
| `aliases_servicos` | Nomes alternativos que podem identificar um ou mais serviços |
| `chamados` | Incidentes, status, prioridade, resumo, tipo, escopo e autoria |
| `observacoes` | Observações vinculadas aos chamados |
| `auditoria` | Eventos de solicitação, avaliação, confirmação e resultado das ferramentas |

O módulo `data.py` contém a carga inicial da versão 0.1 e uma classificação inicial dos seis chamados baseada nos resumos originais. Datas e autores históricos que não estavam disponíveis são mantidos como nulos. Os serviços e chamados iniciais preservam seus dados e IDs.

Uma transação cria o esquema, importa os dados e define a versão do esquema mediante `PRAGMA user_version`. Nas próximas aberturas, o banco já inicializado é reutilizado. O módulo `database.py` habilita as chaves estrangeiras, usa consultas SQL parametrizadas e controla commit e rollback. Os testes utilizam bancos temporários, com as mesmas tabelas e restrições.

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

Cada chamada é identificada por um ID de solicitação e um ID de execução. São registrados momento em UTC, usuário, perfil, ferramenta, argumentos, evento, código de resultado e ID do chamado quando disponível.

Os campos de texto livre são representados no log por tamanho e hash SHA-256, enquanto o conteúdo dos chamados e observações fica nas respectivas tabelas. Solicitações inválidas, recusas de permissão, duplicidades e cancelamentos também possuem registros. A gravação do incidente e seu evento de sucesso fazem parte da mesma transação. Se ocorrer uma falha, a transação é desfeita.

A auditoria é persistente no SQLite local. Usuários com acesso direto ao arquivo do banco possuem capacidade de alterá-lo. A criação inicial do banco e a auditoria são operações técnicas automáticas.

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
| `tests/` | Testes automatizados |

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes verificam a preservação da versão 0.1, migração repetível, persistência, permissões, validação, confirmações, cancelamentos, aliases, duplicidades concorrentes, observações, auditoria e falhas transacionais. As respostas generativas do modelo também merecem avaliação com exemplos reais no terminal, pois podem surgir alucinações.

## Referências

- [Tool calling do Ollama](https://docs.ollama.com/capabilities/tool-calling)
- [SQLite no Python](https://docs.python.org/3/library/sqlite3.html)
- [Índices únicos parciais do SQLite](https://www.sqlite.org/partialindex.html)
- [Transações do SQLite](https://www.sqlite.org/lang_transaction.html)
