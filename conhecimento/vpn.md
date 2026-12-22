# Manual técnico da VPN corporativa

## Conexão interrompida após alguns minutos

**Sintomas:** a VPN conecta inicialmente, mas a sessão cai após alguns minutos, interrompendo o acesso remoto e exigindo uma nova conexão.

**Diagnóstico:** consulte primeiro o estado do serviço VPN e os incidentes ativos. Se houver instabilidade geral, informe o chamado relacionado e encaminhe o acompanhamento à infraestrutura. Se o serviço estiver operacional, pergunte se a conexão com a internet também cai e se o problema ocorre em outra rede autorizada. Registre os horários das desconexões e o código de erro apresentado pelo cliente.

**Orientação N1:** encerre a sessão VPN e tente uma nova conexão uma vez. Verifique a estabilidade da internet e se o computador está conectado à rede esperada. Preserve as configurações de segurança. Se as quedas persistirem, encaminhe os horários e o código de erro ao N2.

## Acesso remoto bloqueado, senha expirada ou falha de autenticação

**Sintomas:** o acesso remoto está bloqueado, a VPN solicita credenciais repetidamente, informa acesso negado ou senha expirada, ou falha durante a autenticação multifator (MFA).

**Diagnóstico:** confirme se o usuário utiliza a conta corporativa correta, se existe um aviso de senha expirada e se consegue acessar outros serviços da empresa. Verifique se a notificação MFA corresponde a uma tentativa de acesso iniciada pelo próprio usuário.

**Orientação N1:** peça que o usuário confira o nome da conta e conclua o processo de autenticação autorizado. Se houver bloqueio de conta, senha expirada ou ausência do segundo fator, encaminhe para o procedimento oficial de identidade e acesso. Nunca solicite senha, códigos MFA ou dados de recuperação em um chamado.

## VPN não estabelece conexão

**Sintomas:** o cliente VPN fica carregando ou exibe erro de tempo limite antes de conectar à rede corporativa.

**Diagnóstico:** confirme se há conectividade com a internet e se a VPN está disponível no monitoramento. Registre a mensagem exata do cliente, o horário e se outros funcionários estão afetados.

**Orientação N1:** abra o cliente VPN aprovado pela empresa, confirme se o perfil corporativo selecionado é o habitual e tente estabelecer conexão uma vez. Se houver indisponibilidade geral ou erro de certificado, encaminhe para a equipe de infraestrutura. Não ignore alertas de certificado nem desabilite controles de segurança.
