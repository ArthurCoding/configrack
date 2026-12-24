# Laboratório MikroTik CHR (VMware)

Arquivos desta pasta, gerados pelo driver (não à mão):
- `topologia-lab.json`: a mesma topologia do laboratório VyOS, com hostname `CHR-LAB`.
- `chr-teste.rsc`: script sem isolamento. Idêntico, byte a byte, ao que foi importado com sucesso em 2026-10-31.
- `chr-teste-isolamento.rsc`: o mesmo com `isolate_vlans: true` (firewall de filtro de 16/11). **Ainda não testado.**

Teste em VM **não equivale a teste em equipamento físico**.

## Já provado (2026-10-28 a 31)


| Item | Resultado no CHR 7.23.8 |
|---|---|
| `/import` do `chr-teste.rsc` | `Script file loaded and executed successfully` |
| Achado A: CHR já tem dhcp-client na ether1 | Corrigido com `:if ([:len ...]] = 0)`; os dois ramos funcionam |
| Achado B: `/user add` sem senha trava o import | Corrigido: o script não cria usuário; o admin é criado no console |
| Achado C: `reverse-proxy` (443) ligado | Corrigido: `/ip service print` mostra X |
| Relógio | `time-zone-autodetect: no`, `America/Fortaleza` |
| Kali na VLAN 10 (VMnet1) | DHCP 192.168.10.200, ping no gateway e em 8.8.8.8 (NAT) |

Em 2026-11-23 foi constatado que o driver tinha voltado à versão de 19/10 (perda da versão de 21 a 31/10). As quatro correções foram reaplicadas e o teste `test_mikrotik_keeps_chr_lab_fixes` impede que voltem a se perder.

## Pendente: isolamento entre VLANs

Objetivo: provar que a VLAN 20 não alcança a VLAN 10, que a gerência (VLAN 10) alcança a 20 e que as duas continuam com internet.

Preparação:
1. O script não é re-executável. Volte ao snapshot de antes do script ou faça `/system reset-configuration skip-backup=yes` e repita a preparação do roteiro original (senha, IP temporário, `scp`). **Remova o IP temporário antes do import** (incidente de 31/10).
2. Precisa de um cliente na VLAN 20: ligue o adaptador 3 do CHR (ether3) a uma rede host-only nova (ex.: VMnet2) e ponha uma segunda VM nela, ou mude a Kali para a VMnet2 nessa etapa.
3. `/import file-name=chr-teste-isolamento.rsc`.

Testes (anote a saída de cada um):

| # | Onde | Comando | Esperado |
|---|---|---|---|
| I1 | CHR | `/ip firewall filter print` | 4 regras ConfigRack, nesta ordem, sem regra accept genérica antes |
| I2 | CHR | `/interface list member print` | vlan10 e vlan20 em CONFIGRACK-VLANS |
| I3 | cliente VLAN 20 | `ping -c 3 192.168.20.1` e `ping -c 3 8.8.8.8` | respondem (gateway e NAT) |
| I4 | cliente VLAN 20 | `ping -c 3 <IP do cliente da VLAN 10>` | **sem resposta** |
| I5 | cliente VLAN 10 | `ping -c 3 <IP do cliente da VLAN 20>` | responde (gerência alcança todas) |
| I6 | CHR | `/ip firewall filter print stats` | contador da regra "isolamento entre VLANs" subiu depois do I4 |

Observações:
- O PC Windows em 192.168.10.254 serve como "cliente da VLAN 10" no I4 se o firewall do Windows responder a ping; se não responder, o I4 não prova nada. Prefira a Kali.
- No I5 a resposta volta pela regra `established,related`: é o comportamento esperado.
- Se I4 responder, **pare** e mande a saída de I1 e I6.
