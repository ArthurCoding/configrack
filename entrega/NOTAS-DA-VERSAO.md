Primeira versão entregável do ConfigRack.

**O que faz:** importa o `/export` de um MikroTik (RouterOS v7), aponta riscos de hardening, monta a topologia de VLANs,
calcula o score e gera o relatório do auditor e a configuração corrigida. Nada é aplicado no equipamento.

**Cobertura por fabricante:** MikroTik, VyOS, Cisco IOS XE, Fortinet, Palo Alto, Sophos e EdgeOS geram a configuração do
equipamento (o que cada um não gera aparece na tela, em "O que este vendor NÃO gera"). Huawei gera só um trecho
(VLANIF e portas de acesso): criação de VLANs, troncos, WAN, NAT, DHCP, SSH e isolamento ficam fora.

**Fontes:** cada driver lista as páginas oficiais consultadas. Comandos que a documentação oficial não confirmou por
completo aparecem em "Itens não confirmados na fonte oficial" e precisam de conferência antes de aplicar.

**Verificado antes de publicar (CI desta tag):** testes Python em SQLite e PostgreSQL 16, fluxo completo no navegador
(login com MFA → importar → gerência e isolamento → salvar → gerar → score → baixar), Batfish na config Cisco e teste de
fumaça do container (sobe, responde, grava e mantém os dados após reiniciar; backup e restauração com o app parado) e o
app inteiro rodando no PostgreSQL com o usuário restrito de `deploy/db-hardening.sql` e `DB_INIT=off`: login com MFA,
cadastro, topologia, monitor e auditoria funcionam, e esse usuário não consegue apagar nem alterar a trilha de auditoria.

**Verificado em laboratório (MikroTik):** a configuração gerada para MikroTik é aplicada por `/import` num RouterOS CHR
7.23.8 de verdade, em VM no CI (workflow `laboratorio`), e com dois clientes nas portas de acesso o teste prova: VLAN 20
não alcança a VLAN 10 e o bloqueio é contado pela regra de isolamento do roteador; a gerência alcança as outras VLANs; o
SSH do roteador responde para a gerência e recusa a VLAN 20; a saída para a internet passa pelo NAT; as 4 regras ficam na ordem certa e as
duas VLANs na lista de isolamento. No mesmo laboratório, o monitoramento real: o ConfigRack mostra o CHR online, marca
atenção e depois offline quando a VM é desligada, mostra a queda no painel (última hora e tela cheia), volta a online
quando ela é religada e não conta como queda o período em manutenção; a disponibilidade mostrada bate com uma conta
independente feita a partir dos eventos.

**Verificado em laboratório (VyOS):** o VyOS rolling oficial (2026.12.15) é instalado em disco virtual no CI e recebe o
script gerado pelo console (commit e save sem erro). A ISO tem a assinatura minisign oficial conferida. Clientes nas portas de acesso
recebem IP por DHCP nas duas VLANs e, nas duas, resolvem DNS e navegam pela NAT; VLAN 20 não alcança a VLAN 10 e o bloqueio é contado pela regra 40 do firewall; o SSH
responde no IP de gerência e não responde no gateway da VLAN 20 nem na WAN; depois do reboot a rota padrão volta sozinha e a navegação continua. A rota padrão apareceu
logo após o commit nesta versão (em 15/11, na 2026.03, precisou de `renew dhcp`; a orientação continua no script).
VM não equivale a equipamento físico.

**Corrigido antes da tag:** ligar ou desligar a manutenção de um equipamento passa a valer na hora na linha do tempo e
na disponibilidade (antes só começava ou terminava na próxima mudança de estado).

**Ainda não verificado:** nenhum fabricante foi testado em equipamento físico; Cisco e Fortinet são conferidos no Batfish (modelo da configuração, sem VM: no fluxo testado, uma conexão SSH nova,
o Fortinet nega VLAN comum → gerência e libera gerência → VLAN comum, e um teste de mutação prova que a decisão vem das políticas geradas); Palo Alto e Sophos têm o formato da API conferido contra o SDK oficial do
fabricante (pan-os-python: xpath e XML idênticos; sophosfirewall-python: só o envelope da requisição, a tag VLAN e a chave
Name, e os demais campos da VLAN seguem conferidos só na documentação); Palo Alto, Sophos,
EdgeOS e Huawei não foram aplicados em VM nem em equipamento (as VMs de Cisco, Fortinet, Palo Alto e Sophos exigem conta e licença do fabricante;
EdgeOS e Huawei não têm VM oficial). Configurações marcadas "não testado em equipamento" devem ser revisadas antes
de aplicar.

Instalação: `LEIA-ME-ENTREGA.md` dentro do zip.
