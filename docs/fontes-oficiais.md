# Fontes oficiais por vendor — NetConfig Pro

**Consulta em:** 2026-10-17
**Regra:** um driver só entra no registro com fonte oficial do fabricante e só gera o que foi lido nela.
O que não foi verificado fica registrado aqui como pendente e **não é gerado por palpite**.

## Resumo

| Vendor | Estado | Lido na doc oficial | Pendente |
|---|---|---|---|
| MikroTik RouterOS | Driver ativo, não testado em equipamento | VLAN filtering, DHCP (server, network, client), pool, NAT masquerade, `time-zone-name`, `/ip service address`, firewall de filtro forward com listas de interfaces (16/11) | `disabled=yes` em `/ip service` e `/user add`, interação com `time-zone-autodetect` |
| VyOS (rolling) | Driver ativo, não testado em equipamento | hostname, timezone, SSH listen-address, bridge VLAN-aware, vif, DHCP, NAT masquerade, commit/save, forward filter com interface-group (16/11) | usuário admin (exige credencial), se `br0.N` casa no forward filter (conferir em VM), alvo rolling vs 1.4 |
| Palo Alto PAN-OS | Driver ativo (XML API), não testado em equipamento | Subinterface L3 (tag, ip), zona, virtual router, import no vsys (SDK oficial); validate full antes do commit | hostname, timezone, admin, WAN, NAT, DHCP, políticas; sintaxe CLI `set` |
| Sophos Firewall (SFOS) | Driver ativo (XML API), **evidência parcial não oficial**, não testado em equipamento | Parâmetros do Add VLAN (19.0); formato Request/Set (21.0); raiz `VLAN` (SDK da Sophos) | Amostra XML oficial; `Interface`, `Hardware`, `IPv4Configuration` só da comunidade; WAN, NAT, DHCP, regras |
| Fortinet FortiGate (FortiOS) | Driver ativo, não testado em equipamento | hostname, interface VLAN (type vlan, vlanid, interface, vdom, mode, ip, allowaccess, role), DHCP server, política de firewall com NAT, isolamento entre VLANs (políticas 50000+ID), local-in-policy (HTTPS e SSH só da gerência; página oficial conferida em 24/11 e 07/12) | timezone (tabela 00-86), usuário admin, portas de acesso, rota estática, limites de tamanho de nomes; `intf "any"` na local-in-policy não citado na página oficial |

## MikroTik RouterOS
- Fonte: https://help.mikrotik.com/docs/spaces/ROS/pages/28606465/Bridge+VLAN+Table
- Versão: a página não informa (marcada como congelada). Confirmar a versão alvo do RouterOS.
- Verificado:
  - Criar a bridge sem `vlan-filtering`, montar portas e tabela e só então ativar; a página avisa de lockout.
  - `pvid` não tem efeito até o filtering ser ativado.
  - `frame-types` só tem efeito com `ingress-filtering=yes`.
  - A bridge é a porta da CPU: entra como membro `tagged` em cada VLAN usada para gerência.
  - Uma VLAN por entrada em portas de acesso.
- **Defeito corrigido:** o gerador definia `frame-types` sem `ingress-filtering=yes`. Agora define nas portas e na própria bridge.
- Conferido em 2026-10-19 (páginas oficiais, marcadas como congeladas; o manual novo está em https://manual.mikrotik.com/docs/introduction/):
  - IP Services: só os 8 serviços existentes podem ser alterados; `address` aceita lista de prefixos; a doc recomenda desabilitar os não usados.
  - DHCP: `/ip dhcp-server add name= interface= address-pool= disabled=no`, `/ip dhcp-server network add address= gateway= dns-server=`, `/ip dhcp-client add interface= disabled=no` (o cliente nasce `disabled=yes`).
  - IP Pools: `/ip pool add name= ranges=inicio-fim`. NAT: masquerade em `srcnat` com `out-interface`, indicado para IP público dinâmico (a doc usa também `src-address`, que o gerador não define).
  - Clock: propriedade `time-zone-name` (diferencia maiúsculas); `time-zone-autodetect` tem padrão `yes`. User: grupos `read`, `write`, `full`.
- Conferido em 2026-11-16 (Filter, Building Advanced Firewall e Common Firewall Matchers and Actions, páginas congeladas atualizadas em 2025-08 e 2026-03):
  - `chain=forward`, `action=accept|drop`, `connection-state=established,related,untracked` e `invalid` (a doc recomenda descartar `invalid` no forward e no input).
  - `/interface list add name=` e `/interface list member add interface= list=`; `in-interface`, `in-interface-list` e `out-interface-list` valem sem restrição de cadeia; `comment`.
  - A doc não diz explicitamente que as regras são avaliadas de cima para baixo (fica implícito em "accept: não passa para a próxima regra"). Como `add` põe a regra no fim, o script pede para conferir regras accept anteriores.
- **Ainda não confirmado na doc** (listado em `META["unverified"]`): `disabled=yes` em `/ip service set` e em `/user add`; lista de serviços separada por vírgula; `time-zone-autodetect` precisar ser desligado; `dns-server` com dois valores. O serviço `www-ssl` não é desabilitado pelo gerador.

## VyOS (driver ativo)
- Fontes: https://github.com/vyos/vyos-1x (definições de configuração, ramo rolling) e https://github.com/vyos/vyos-documentation. Conferido em 2026-10-18.
- Verificado e gerado:
  - `set system host-name`, `set system time-zone` (nome IANA), `set service ssh listen-address`.
  - Bridge VLAN-aware: `set interfaces bridge br0 enable-vlan`, `member interface <if> native-vlan` (acesso), `allowed-vlan` (tronco), `vif <id> address` e `description`.
  - WAN: `set interfaces ethernet <if> address 'dhcp'`.
  - DHCP: `shared-network-name ... subnet ... subnet-id` (obrigatório), `option default-router`, `option name-server` (um comando por servidor), `range 0 start/stop`.
  - NAT: `set nat source rule 100 outbound-interface name` e `translation address 'masquerade'`; `commit` e `save`.
- Conferido em 2026-11-16 em https://docs.vyos.io/en/latest/configuration/firewall/ (ipv4, groups, index):
  - `set firewall ipv4 forward filter rule <n> action accept|drop`, `state established|related|invalid` (sem `enable`), `inbound-interface name|group`, `outbound-interface group`, `description`.
  - `set firewall group interface-group <nome> interface <if>` (um comando por membro; a doc usa subinterface com ponto, ex. `eth2.2001`).
  - Sem `default-action`, a cadeia base fica `accept` (dito na doc): a internet segue liberada.
  - **Não dito na doc:** se a VLAN da bridge (`br0.N`) casa como interface no forward filter. Está em `META["unverified"]` até o teste em VM.
- **Não suportado (não gerado):** usuário admin (o VyOS exige senha ou chave pública e o script não carrega segredos); restrição de SSH por origem.
- Premissas: porta N do modelo neutro = `eth(N-1)`; alvo = ramo rolling. O ramo 1.4 está como `sagitta-public-unmaintained`: **decisão da equipe de infra**.
- Não testado em equipamento. Teste automático garante que só saem comandos de prefixos conferidos.

## Palo Alto PAN-OS
- Fonte 1: https://origin-docs.paloaltonetworks.com/pan-os/11-1/pan-os-web-interface-help/network/network-interfaces/layer-3-subinterface (11.1, interface web)
  - Sufixo da subinterface de 1 a 9.999; tag VLAN de 1 a 4.094 (recomendado igual ao sufixo).
  - IPv4: Static, PPPoE ou DHCP Client. Cada subinterface associa zona de segurança e virtual router.
  - Management profile em Advanced > Other Info. MTU de 576 a 9.192.
- Fonte 2: https://docs.paloaltonetworks.com/ngfw/pan-os-cli-quick-start/use-the-cli/commit-configuration-changes
  - `configure` entra no modo de configuração; mudanças vão para a candidate configuration.
  - `validate full` e `show jobs id <id>` antes do `commit`; commits entram numa fila.
  - A página não informa a versão do PAN-OS e não explica o comando `set`.
- Implicação para o modelo neutro: PAN-OS exige **zona** (e virtual router) por subinterface. O modelo ganhou o campo opcional `zone` por VLAN; só os drivers com `META["requires"]` o exigem (o gerador responde 422 se faltar).
- **Driver ativo** (saída `api_xml`, conferido em 2026-10-18): o SDK `pan-os-python` fornece os caminhos XML e aplica com `xapi.set(xpath, element)`.
  - Subinterface: `/config/devices/entry[@name='localhost.localdomain']/network/interface/ethernet/entry[@name='ethernetX/Y']/layer3/units/entry[@name='ethernetX/Y.<tag>']` com `tag` e `ip`.
  - Zona: `.../vsys/entry[@name='vsys1']/zone/entry[@name=<zona>]` com `network/layer3/member`. Virtual router: `.../network/virtual-router/entry[@name='default']/interface/member`. Import: `.../vsys/entry[@name='vsys1']/import/network/interface`.
  - Nome da subinterface = `<base>.<tag>` (comportamento do SDK).
  - Premissas: porta N = `ethernet1/N`; vsys1; virtual router `default`; a porta de tronco já existe como layer3; subinterface sobre a primeira porta de tronco da VLAN.
  - **Não suportado:** hostname, timezone, admin (senha), WAN, NAT, DHCP, políticas de segurança, perfil de gerência, portas de acesso.
  - A chave de API nunca entra na saída; ordem de aplicação: candidate configuration, `validate full`, `commit`.

## Sophos Firewall (SFOS)
- Fonte 1: https://docs.sophos.com/nsg/sophos-firewall/19.0/api/configure/network/vlan/operations/AddVLAN&EditVLAN.html (API 19.0)
  - Obrigatórios: Hardware/Interface e Zone. VLANID de 1 a 4094. IPv4Assignment: Static, PPPoE ou DHCP.
  - IPAddress e Netmask; Name com até 58 caracteres.
  - A amostra XML da página veio ilegível: os nomes dos elementos XML não foram confirmados.
- Fonte 2: https://docs.sophos.com/nsg/sophos-firewall/21.0/api/apiContentPage.html (API 21.0)
  - A saída não é script de CLI: é requisição para `https://<ip>:<porta>/webconsole/APIController?reqxml=...`
  - Envelope `<Request APIVersion="...">` com `<Login>` (usuário e senha no próprio XML) e operação Set (add/update), Get ou Remove.
  - Códigos: 200 aplicado, 502 já existe, 526 não existe, 599 sem privilégio.
  - A página não diz se é preciso habilitar a API nem liberar o IP do cliente.
- A página da REST API nova (`firewall-config-openapi`) falhou ao carregar.
- Implicação: credenciais vão no corpo da requisição, então nunca no payload gerado: só no momento do deploy (pilar 1).
- **Driver ativo (2026-10-19), com evidência parcial.** A página oficial não traz a amostra XML, então o formato foi montado assim:
  - **Oficial:** envelope `<Request><Login>…</Login><Set operation="add"><Entidade>…</Entidade></Set></Request>` e elementos com o nome dos parâmetros (exemplo IPHost: `Name`, `IPAddress`); parâmetros `Name` (até 58), `Zone`, `VLANID`, `IPv4Assignment`, `IPAddress`, `Netmask`.
  - **SDK publicado pela Sophos** (`sophos/sophos-firewall-sdk`): tag raiz `VLAN`; o SDK não tem modelo de criação de VLAN.
  - **Comunidade Sophos (NÃO oficial):** duas exportações XML (firmware 18.5) mostram `<VLAN>` com `Zone`, `Interface`, `Hardware` (`<Porta>.<VLANID>`), `Name`, `VLANID`, `IPv4Configuration`, `IPv4Assignment`, `IPAddress`, `Netmask`. Só `Interface`, `Hardware` e `IPv4Configuration` dependem exclusivamente dessa fonte.
  - Os itens de evidência fraca estão em `META["unverified"]`. Testar em firewall de laboratório antes de uso real.
- O driver emite só os blocos `<Set>`: o envelope e o `<Login>` (usuário e senha) ficam de fora e entram no momento de aplicar.
- Premissas: porta N = `PortN`; VLAN sobre a primeira porta de tronco; exige `zone`. Não gerado: hostname, timezone, admin, WAN, NAT, DHCP, regras, portas de acesso.
- A comunidade relata falhas de importação com `Name` ou `GatewayName`/`GatewayAddress` incorretos.

## Fortinet FortiGate (FortiOS) (driver ativo)
- Fonte: https://github.com/fortinetdev/terraform-provider-fortios (docs dos recursos e código). Conferido em 2026-10-18. O site de documentação da Fortinet é renderizado por JavaScript e não é legível pela ferramenta.
- Verificado e gerado:
  - `system_global`: `hostname`.
  - `system_interface`: `type vlan`, `vlanid` (1 a 4094), `interface` (pai), `vdom` (obrigatório), `mode` (static, dhcp, pppoe), `ip`, `allowaccess`, `role` (lan, wan, dmz, undefined).
  - Exemplo de CLI do repositório: `config system interface` / `edit` / `set vdom` / `set ip <ip> <máscara>` / `set allowaccess ping http https` / `next` / `end`.
  - `systemdhcp_server`: `fosid`, `interface`, `netmask`, `default-gateway`, `dns-service` (local, default, specify), `dns-server1/2`, `ip-range` (`start-ip`, `end-ip`).
  - `firewall_policy`: `policyid`, `name`, `srcintf`, `dstintf`, `srcaddr`, `dstaddr`, `action accept`, `schedule`, `service`, `nat enable`; objetos `all`, `ALL` e `always` aparecem nos exemplos.
- Premissa: os nomes da CLI são os nomes da API usados pelo provider (ex.: `ip-range`, `default-gateway`). O repositório mostra isso no código; a sintaxe de blocos aninhados (`config ip-range`) segue o padrão do exemplo de interface e deve ser conferida no equipamento.
- **Não suportado (não gerado):** timezone (número 00 a 86, tabela fora da fonte); usuário admin (exige senha); portas de acesso (exigiriam switch/hardware-switch); trusted hosts e isolamento entre VLANs; rota estática.
- Premissas: porta N = `portN`; VDOM `root`; a interface de VLAN nasce sobre a primeira porta de tronco que leva a VLAN. VLAN sem tronco recebe aviso e não é gerada.
- Limite de tamanho de `name`/`alias` não conferido: o nome da VLAN vai em comentário e a política usa `vlan<id>-internet`.
- Versão alvo: confirmar com a equipe de infra (o provider cobre 6.0 a 7.6). Não testado em equipamento.

## Fontes alternativas aos PDFs: repositórios públicos dos fabricantes
Consulta em 2026-10-17. O site de documentação da Fortinet não é legível pela ferramenta, então foram lidos
repositórios públicos que trazem os campos, faixas e valores. Limite: descrevem o modelo de dados (campos e valores),
não substituem o manual para comandos e fluxos.

- **Fortinet** — `fortinetdev/terraform-provider-fortios` (README: cobre FortiOS 6.0, 6.2, 6.4, 7.0, 7.2, 7.4 e 7.6).
  - `system_interface`: `vlanid` (1 a 4094), `interface` (pai), `vdom` (obrigatório), `mode` (static, dhcp, pppoe), `ip`,
    `allowaccess`, `role` (lan, wan, dmz, undefined), `alias`, `description`, `status` (up, down).
  - `system_global`: `timezone` é um **número de 00 a 86**; a página manda executar `set timezone ?` no equipamento
    para ver a lista. A tabela número-cidade **não está no repositório**: o timezone do FortiGate segue pendente.
  - Não foi possível confirmar daqui a titularidade da organização `fortinetdev`; conferir no registro do provider.
- **Palo Alto** — `PaloAltoNetworks/pan-os-python` (SDK). `Layer3Subinterface` tem `tag` (int) e `ip` (entrada), mapeados
  para caminhos do modelo XML do PAN-OS, com controle por versão. Faixas (tag 1 a 4094) continuam vindo da doc oficial 11.1.
- **VyOS** — `vyos/vyos-1x`. Definições formais de configuração em `interface-definitions/*.xml.in`.
  - Lido o ramo `rolling` (commit de 2026-10-17): `vif` aceita VLAN ID de 0 a 4094. Existem definições de
    `system_host-name`, `system_time-zone`, `system_login`, `service_dhcp-server`, `service_ssh` e `nat`.
  - O ramo da 1.4 existe como `sagitta-public-unmaintained` (código público sem manutenção). Decidir o alvo: rolling ou 1.4.
- **Sophos** — nenhum repositório oficial acessível (nomes tentados: `sophos/sophosfirewall-python`,
  `sophos-iops/sophosfirewall-python`). Segue a documentação web da API.
