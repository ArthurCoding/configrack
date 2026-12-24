# Resultado do teste do driver VyOS em VM — 2026-11-15

Método: roteiro `roteiro-vyos.md`. Script `vyos-teste-2026-11-07.conf` (gerado pelo driver antes deste teste), digitado no console da VM linha por linha, no modo de configuração. O teste foi aplicado duas vezes a partir do mesmo snapshot, com o mesmo resultado.

Teste em VM **não equivale a teste em equipamento físico**.

## Ambiente

| Item | Valor |
|---|---|
| VyOS | 2026.03, release train circinus, flavor generic, instalado em disco (`show system image`) |
| Hipervisor | VMware Workstation, 4 adaptadores e1000 |
| Interfaces | eth0 = 00:0c:29:1b:d0:98 (NAT/WAN), eth1 = :a2 (VMnet1), eth2 = :ac, eth3 = :b6 — ordem igual à do roteiro |
| PC | 192.168.10.254 na VMnet1 |
| Snapshots | `antes-do-script` e `antes-do-script-senha-nova` |

Preparação feita antes do teste:
- A senha do usuário `vyos` foi redefinida pela opção oficial do GRUB ("Boot options > Select boot mode > Password reset"), porque a senha da instalação não era conhecida.
- O adaptador 1 (WAN) estava configurado para não conectar ao ligar; foi ligado.
- Os serviços do Windows "VMware NAT Service" e "VMnetDHCP" estavam parados (inicialização manual); foram iniciados.

## Resultados

| # | Teste | Resultado |
|---|---|---|
| — | 29 linhas `set` pendentes antes do commit (`compare commands`) | OK, igual ao script |
| — | Linhas de comentário `#` | **Aceitas**, sem erro |
| — | Caractere `?` em comentário | **Consumido pelo shell** (abre a ajuda); sem erro, mas o texto some. Driver corrigido: não gera mais `?` |
| T1 | `commit` e `save` | OK, sem nenhuma mensagem de erro; `config.boot` contém `VYOS-LAB` |
| T2 | `show interfaces` | OK: eth0 192.168.15.139/24 por DHCP; br0.10 = 192.168.10.1/24; br0.20 = 192.168.20.1/24 |
| T3 | membros da bridge | OK: eth1 native-vlan 10, eth2 native-vlan 20, eth3 allowed-vlan 10 e 20 |
| T4 | `bridge vlan show` | OK: eth1 VLAN 10 PVID sem tag; eth2 VLAN 20 PVID sem tag; eth3 10 e 20 com tag. **As portas não ficam com a VLAN 1**; só a própria br0 tem PVID 1 |
| T5 | DHCP | OK: 6 linhas por VLAN. Oferta real para a VLAN 10 (DISCOVER em modo relay a partir do PC): IP 192.168.10.100, máscara /24, gateway 192.168.10.1, DNS 1.1.1.1 e 8.8.8.8, concessão 86400 s |
| T6 | `show nat source rules` | OK: regra 100, saída eth0, masquerade. Conntrack mostrou tráfego de 192.168.10.254 traduzido para o IP da WAN |
| T7 | rota padrão | **FALHOU após o commit (2 de 2 vezes).** OK depois de `renew dhcp interface eth0` (estática, distância 210, via 192.168.15.2) |
| T8 | `ping 8.8.8.8` | Falhou sem a rota; 3/3 depois do `renew` |
| T9 | `date` | OK: horário -03 |
| T10 | SSH | OK: escuta só em 192.168.10.1:22; pela WAN a porta 22 fica fechada |
| T11 | do PC | OK: ping 3/3 e banner `SSH-2.0-OpenSSH_9.2p1` |

## Causa provável do T7

No log (`journalctl`), o hook do cliente DHCP enviou ao FRR `ip route 0.0.0.0/0 192.168.15.2 eth0 tag 210` com sucesso às 08:35:08. Um segundo depois (08:35:09–10), o `watchfrr` registrou leitura e escrita da configuração do FRR, ou seja, o commit regravou a configuração a partir da config do VyOS, que não contém a rota do DHCP. Depois disso, `show running-config` do FRR não tinha nenhuma rota `0.0.0.0/0`.

Conclusão: comportamento do VyOS 2026.03 quando a WAN recebe DHCP no mesmo commit que altera outras partes da configuração. Não é erro do script gerado. Não foi testado se o mesmo acontece no boot; isso exige login no console depois de reiniciar.

Mudança no driver: o script passa a terminar com a orientação de conferir a rota e, se faltar, rodar `run renew dhcp interface <wan>`. Isso entra como comentário, não como comando, porque a regra do projeto só permite gerar comandos lidos na documentação oficial.

## Não feito (depende do Arthur)

- Cliente real na VLAN 10 (Kali): DHCP de verdade, `nslookup google.com` e tráfego pela NAT. Falta o login da VM da Kali.
- Conferir a rota padrão depois de um reboot do VyOS.
- VLAN 20 com cliente (opcional no roteiro).
