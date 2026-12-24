# Manual técnico de e-mail corporativo

## Mensagens não enviam ou não chegam

**Sintomas:** mensagens ficam na caixa de saída, retornam com mensagem de falha ou não aparecem na caixa de entrada.

**Diagnóstico:** consulte a disponibilidade do serviço de e-mail e os chamados ativos. Determine se o problema envolve envio, recebimento ou um destinatário específico. Registre o código do aviso de entrega, sem expor o conteúdo confidencial da mensagem.

**Orientação N1:** confira o endereço do destinatário e se o cliente está conectado. Consulte as pastas de saída e de mensagens indesejadas quando apropriado. Se houver uma falha geral, acompanhe a ocorrência registrada. Encaminhe erros persistentes de entrega ou sincronização à equipe de comunicação.

## Erro de autenticação no e-mail

**Sintomas:** o cliente de e-mail solicita credenciais novamente, exibe erro de login ou não consegue concluir a autenticação multifator.

**Diagnóstico:** confirme se a conta corporativa selecionada é a esperada e se o usuário consegue acessar o webmail oficial. Verifique se existe aviso de conta bloqueada ou senha expirada.

**Orientação N1:** solicite ao usuário que autentique pelo portal oficial e siga os procedimentos corporativos de identidade caso haja bloqueio. Não peça a senha nem os códigos MFA. Se o acesso ao webmail funcionar, mas o cliente continuar falhando, registre a versão do cliente e encaminhe ao suporte especializado.

## Configuração ou sincronização do cliente

**Sintomas:** a conta foi configurada no dispositivo, mas mensagens antigas, pastas ou calendários não sincronizam.

**Diagnóstico:** verifique se a conexão está disponível, se a conta correta está selecionada e se o problema também ocorre pelo webmail. Identifique o dispositivo, a versão do aplicativo e o horário da última sincronização.

**Orientação N1:** tente uma nova sincronização pelo cliente corporativo autorizado. Evite remover a conta, apagar arquivos locais ou alterar servidores e portas sem orientação da equipe responsável. Se o problema persistir, registre os sintomas e encaminhe para o N2.

## Investigação N2 de entrega, armazenamento e dependências

Quando o e-mail apresenta atraso de entrega, compare os registros FILA_SMTP_ESGOTADA com a quantidade de mensagens na fila. Quando houver COTA_ESGOTADA, corrobore com a utilização de armazenamento. Erros de certificado devem ser confrontados com os registros de validade e a taxa de falhas TLS. Verifique DNS e autenticação se as mensagens indicarem falhas nesses componentes.

Registre as ocorrências e os valores das métricas no intervalo observado. Evite atribuir o problema a uma mudança recente sem sinais diretos que sustentem essa conclusão. Encaminhe os dados à equipe fictícia de comunicação ou identidade, conforme o serviço afetado.
