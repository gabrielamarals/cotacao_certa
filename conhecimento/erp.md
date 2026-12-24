# Manual técnico do ERP corporativo

## Falha de acesso ou erro de login

**Sintomas:** a página de autenticação do ERP não abre, retorna erro ao entrar ou informa que o usuário não tem acesso.

**Diagnóstico:** consulte o status do ERP e verifique se existem chamados ativos. Confirme se a rede corporativa está acessível, se o endereço é o portal oficial e se a falha afeta outros usuários. Anote a mensagem de erro sem coletar senhas.

**Orientação N1:** teste o acesso ao ERP em uma nova janela do navegador corporativo. Confirme a conta utilizada e se o problema também acontece após novo login. Caso o acesso seja negado ou haja suspeita de falta de permissão, encaminhe ao responsável pelo ERP; alterações de perfil exigem autorização.

## Lentidão ou erro durante uma operação

**Sintomas:** o ERP abre, mas consultas ou telas demoram, retornam erro de processamento ou não carregam resultados.

**Diagnóstico:** identifique o módulo afetado, o horário, o código de erro e se o problema ocorre para outros usuários. Verifique a disponibilidade do serviço e os incidentes abertos.

**Orientação N1:** tente recarregar uma tela de consulta quando não existir uma operação de escrita em andamento. Se a falha ocorrer durante uma gravação, verifique primeiro se o registro foi concluído. Evite reenviar pedidos, lançamentos ou transações sem verificar o resultado, pois isso pode duplicar dados. Encaminhe falhas persistentes ao N2 com o contexto registrado.

## Falha de permissão em um módulo

**Sintomas:** o usuário autentica no ERP, porém recebe mensagem de acesso restrito ao abrir uma funcionalidade específica.

**Diagnóstico:** identifique o módulo, a funcionalidade e se o acesso já funcionava anteriormente. Compare o relato com os incidentes ativos, evitando solicitar informações financeiras ou pessoais desnecessárias.

**Orientação N1:** encaminhe a solicitação ao responsável por autorizar o acesso ao módulo. O suporte registra o erro e a necessidade operacional, mas a concessão de privilégios segue o processo de autorização da empresa.

## Investigação N2 de conexões, versões e filas

Para o ERP lento ou indisponível, compare os logs com as métricas da aplicação e do banco ERP. O evento POOL_ESGOTADO acompanhado de utilização elevada do pool de conexões identifica um problema de capacidade no componente observado. Um ERP que apenas relata erros de dependência exige a consulta do componente responsável.

O evento VERSAO_INCOMPATIVEL deve ser correlacionado com a taxa de erros e o histórico de alterações. O evento FILA_PROCESSAMENTO_ESGOTADA deve ser comparado com o número de tarefas pendentes. Uma implantação anterior à falha é uma pista, insuficiente para confirmar uma causa por si só. Preserve os horários, códigos e indicadores para o encaminhamento à equipe responsável pela aplicação.

No laboratório real, HTTP 503 junto de DB_OPERATION_FAILED e uma sonda PostgreSQL indisponível aponta falha de acesso ao banco. HTTP 500 com banco disponível e HTTP_INTERNAL_ERROR indica falha interna da aplicação. Resposta lenta com banco disponível, APPLICATION_PROCESSING_SLOW e duração elevada na sonda ERP indica lentidão no processamento. Compare os horários, registre as evidências e encaminhe ao responsável pelo componente.
