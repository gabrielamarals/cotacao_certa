# ResolveAI

Agente de suporte técnico N1 em Python com Ollama local e o modelo `qwen3:4b`. A primeira versão investiga solicitações, consulta informações de uma empresa fictícia e orienta o usuário ou recomenda o suporte N2.

## Como executar no Windows

Na pasta do projeto, crie um ambiente virtual e instale as dependências.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Abra o aplicativo Ollama e confirme a disponibilidade do modelo com `ollama list`. Se o modelo estiver ausente, use `ollama pull qwen3:4b`.

```powershell
.\.venv\Scripts\python.exe main.py
```

Digite uma solicitação, por exemplo, `Minha VPN não conecta. Existe alguma ocorrência aberta?`. O terminal exibe as ferramentas consultadas, seus resultados e a resposta do ResolveAI. Digite `sair` para encerrar.

## Serviços simulados

| Serviço | Status | Chamados ativos |
| --- | --- | --- |
| vpn | Instável | 3 |
| email | Operacional | 1 |
| erp | Operacional | 0 |
| internet | Indisponível | 1 |

Os dados estão em `data.py`. Chamados nas situações `aberto` e `em_atendimento` são considerados ativos. Consultar um serviço cadastrado sem chamados devolve uma lista vazia. Um serviço desconhecido devolve um erro acompanhado dos serviços disponíveis.

## O que é tool calling?

Tool calling, ou chamada de ferramentas, permite ao modelo de linguagem solicitar funções com parâmetros estruturados. O SDK do Ollama converte a assinatura e a documentação das funções Python em descrições que o modelo recebe via `tools`.

Por exemplo, para investigar o estado da VPN, o modelo pode devolver uma solicitação neste formato.

```json
{
  "function": {
    "name": "consultar_status_servico",
    "arguments": {"servico": "vpn"}
  }
}
```

O agente encontra a função correspondente em `FERRAMENTAS`, valida o nome e os argumentos, executa a consulta e serializa o resultado como JSON. O resultado é anexado ao histórico com o papel `tool` e enviado ao modelo, que decide como prosseguir.

## Como o agent loop funciona

1. Recebe o relato do usuário e cria um histórico contendo o prompt de sistema e a solicitação.
2. Consulta o modelo pelo SDK do Ollama, fornecendo as duas ferramentas.
3. Se houver uma resposta final, apresenta o texto.
4. Se houver chamadas, valida e executa cada uma e adiciona os resultados ao histórico.
5. Consulta novamente o modelo, agora com as informações coletadas.

Cada solicitação possui seu próprio histórico e admite até cinco consultas ao modelo. Se a quinta resposta ainda solicitar ferramentas, o agente informa que a investigação atingiu o limite, pois não haverá outra consulta ao modelo para interpretar seus resultados. Uma rodada pode conter várias chamadas de ferramentas.

Os erros de validação também entram no histórico como respostas das ferramentas, permitindo que o modelo corrija a solicitação ou peça esclarecimentos. A interface apresenta mensagens compreensíveis caso o Ollama esteja indisponível, retorne um erro ou exceda o tempo de espera.

## Estrutura e decisões

| Arquivo | Responsabilidade |
| --- | --- |
| `main.py` | Interação no terminal e criação do cliente local |
| `agent.py` | Prompt, comunicação com o modelo e controle do loop |
| `tools.py` | Funções e validação de chamadas |
| `data.py` | Dados fictícios em memória |
| `tests/` | Testes das funções e do fluxo do agente |

O cliente Ollama é recebido como parâmetro em `responder_solicitacao`. Isso é uma forma de injeção de dependência e permite substituir a conexão real por um cliente simulado durante os testes. Os testes de agente usam objetos de resposta do próprio SDK, com chamadas e mensagens simuladas.

## Testes automatizados

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes usam dados locais e um cliente falso, por isso funcionam sem o serviço Ollama em execução. Eles verificam as consultas, chamadas sucessivas e múltiplas, erros de validação, limite de rodadas e falhas de comunicação.

A qualidade das respostas também precisa ser avaliada com o modelo local por meio de exemplos de atendimento. O prompt orienta o modelo a utilizar somente informações verificadas para fatos da empresa. Como o texto final é gerado pelo modelo, podem ocorrer alucinações mesmo quando o código e as ferramentas funcionam corretamente.

## Referências

- [Documentação oficial do tool calling do Ollama](https://docs.ollama.com/capabilities/tool-calling)
- [Qwen3 4B no Ollama](https://ollama.com/library/qwen3:4b)
