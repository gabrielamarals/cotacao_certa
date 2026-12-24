# Manual técnico de conectividade com a internet

## Sem acesso à internet na unidade

**Sintomas:** o navegador não carrega páginas e aplicativos corporativos externos ficam inacessíveis; outros funcionários da mesma unidade podem apresentar o mesmo problema.

**Diagnóstico:** consulte o status do serviço internet e os chamados ativos. Identifique a unidade, se a conexão usa cabo ou rede sem fio corporativa e se a indisponibilidade afeta várias pessoas.

**Orientação N1:** confira se a estação está conectada à rede autorizada e se o cabo de rede está encaixado quando aplicável. Teste a abertura de uma página conhecida e autorizada. Se várias estações estiverem afetadas ou existir falha de link registrada, encaminhe para infraestrutura com o local e o horário do incidente.

## Internet lenta ou intermitente

**Sintomas:** páginas demoram para carregar, aplicações perdem conexão e reuniões remotas apresentam interrupções.

**Diagnóstico:** verifique se a lentidão afeta todos os destinos ou apenas um serviço. Confirme se o dispositivo está na rede esperada e recolha horários das falhas. Compare com os incidentes ativos.

**Orientação N1:** teste outra página corporativa autorizada e, quando possível, compare com outra estação da mesma rede. Se o problema estiver limitado a um único serviço, investigue esse serviço separadamente. Encaminhe instabilidade recorrente ou generalizada à infraestrutura.

## Falha de resolução de nomes

**Sintomas:** alguns endereços conhecidos não carregam e o navegador apresenta erro de nome de servidor ou DNS.

**Diagnóstico:** registre o endereço corporativo afetado, o código de erro e se outros endereços aprovados funcionam. Consulte o status da internet e os chamados relacionados.

**Orientação N1:** confirme se o endereço foi digitado corretamente e se a estação está conectada à rede corporativa. Se o erro persistir, envie os detalhes à infraestrutura. Alterações de DNS da estação, proxy ou configurações de rede devem seguir as orientações da equipe responsável.

## Investigação N2 do link, perda e DNS

Investigue a disponibilidade, a perda de pacotes e a utilização do link. LINK_DOWN deve ser acompanhado pela métrica de disponibilidade do link; PERDA_PACOTES_ELEVADA deve ser corroborado pela perda de pacotes medida e LINK_SATURADO pela utilização de capacidade no mesmo intervalo.

Se houver indícios de falha de resolução, consulte o resolvedor DNS, seu estado, logs e taxa de falha DNS. Registre quais serviços dependem da rede e o horário das falhas. Um alerta antigo de saturação é contexto histórico; a equipe precisa de evidências atuais antes de apontar a causa.
