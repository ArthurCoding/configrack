# Roteiro de teste: VyOS no VMware
Objetivo: aplicar na sua VM o script que o ConfigRack gera para o VyOS (`vyos-teste.conf`) e descobrir o que o VyOS aceita ou recusa.
Quem encontra os erros é a VM; você só copia os resultados de volta (seção 6). É o mesmo método do teste do CHR.

Arquivos desta pasta (gerados pelo próprio driver, não à mão):
- `topologia-lab.json`: topologia de teste (2 VLANs, 4 portas). Dá para importar na aba Topologia e gerar o script você mesmo.
- `vyos-teste.conf`: o script do driver para essa topologia.

Mapa da topologia (porta neutra N = `eth(N-1)`):

| Porta | Interface VyOS | Papel |
|---|---|---|
| 1 | eth0 | WAN (DHCP + NAT) |
| 2 | eth1 | acesso VLAN 10 (gerência) |
| 3 | eth2 | acesso VLAN 20 |
| 4 | eth3 | tronco VLAN 10 e 20 (sem nada ligado) |

## 1. Antes de começar
- **Desligue a VM do CHR** se ela estiver ligada: o VyOS também usa 192.168.10.1 (VLAN 10) na VMnet1, e os dois no mesmo endereço dão conflito. Use `/system shutdown` no CHR.
- A VMnet1 e o seu PC em 192.168.10.254 são os mesmos do roteiro do CHR (`claude/lab-mikrotik-chr-roteiro.md`, seção 2). Se já fez, não repita.
- A VM do VyOS precisa de **4 adaptadores**, nesta ordem: 1 = NAT, 2 = VMnet1 (host-only), 3 e 4 = qualquer tipo, com "Connect at power on" **desmarcado**. Se a sua VM tem menos, adicione agora (VM desligada).
- Entre no VyOS pelo console da VM com o usuário e senha que você definiu na instalação. Não envie a senha para ninguém.

## 2. Conferir as interfaces (não pule)
No console, modo operacional:
`show interfaces ethernet`
Anote os MACs e confira em *Edit virtual machine settings > Network Adapter > Advanced* que `eth0` = adaptador 1 (NAT), `eth1` = adaptador 2 (VMnet1), `eth2` = adaptador 3, `eth3` = adaptador 4. Se a ordem for outra, **pare** e me mande a saída: o script assume essa ordem.
Anote também a versão: `show version`. O driver diz apenas "rolling"; preciso saber qual versão aceitou ou recusou cada comando.

## 3. Snapshot
Tire um snapshot da VM agora (VM > Snapshot > Take Snapshot, "antes-do-script"). O `commit` aplica de uma vez, mas o snapshot é o jeito mais simples de voltar atrás e repetir o teste.

## 4. Aplicar o script
O script termina em `commit` e `save`. A linha `set service ssh listen-address '192.168.10.1'` reinicia o SSH escutando só nesse IP, então **uma sessão SSH aberta pela rede NAT pode cair no meio do `commit`**. Por isso:

1. Pelo console da VM, descubra o endereço da WAN: `show interfaces ethernet eth0` (campo de IP).
2. No PowerShell do PC: `ssh <seu-usuario>@<ip-da-eth0>` (daqui você consegue copiar e colar; o console do VMware não deixou copiar texto de dentro da VM no teste do CHR).
3. Na sessão, entre no modo de configuração: `configure`.
4. Cole o conteúdo de `vyos-teste.conf` **inteiro**. As linhas que começam com `#` são comentários; **se o VyOS reclamar delas, anote qual linha e a mensagem**, esse é um dos itens do teste.
5. Se a sessão cair, abra o console da VM e confira: `configure` e depois `compare` (mostra o que ainda não foi aplicado) e `show configuration commands`. Se o `commit` foi feito e o `save` não, rode `save`.
6. **Copie toda a saída do `commit`**, principalmente linhas de erro. É o dado mais valioso.

Se algo der erro, **não conserte à mão**: me mande a mensagem exata e volte ao snapshot.
Fonte do método de colar no modo de configuração e dos scripts `vbash`: documentação oficial do VyOS, "Command Scripting" (docs.vyos.io). A página mostra o padrão `#!/bin/vbash`, `source /opt/vyatta/etc/functions/script-template`, `configure`, comandos, `commit`, `exit`; **não mostra `save`** nem como rodar o arquivo localmente, por isso o roteiro usa colar na sessão.

## 5. Verificar (preencha a coluna "Resultado")
Modo operacional (se estiver em `configure`, use `exit`). Se um comando não existir nesta versão, use `?`/Tab para achar o equivalente e me diga qual foi.

| # | Comando | Esperado | Resultado |
|---|---|---|---|
| T1 | `commit` (etapa 4) | termina sem erro; `save` conclui | |
| T2 | `show interfaces` | `eth0` com IP por DHCP; `br0` com `br0.10` = 192.168.10.1/24 e `br0.20` = 192.168.20.1/24 | |
| T3 | `show configuration commands \| match bridge` | as linhas `member interface` (eth1 native-vlan 10, eth2 native-vlan 20, eth3 allowed-vlan 10 e 20) | |
| T4 | no shell Linux do VyOS: `bridge vlan show` | eth1 com VLAN 10 sem tag, eth2 com VLAN 20 sem tag, eth3 com 10 e 20 com tag. **Anote** se as portas aparecem também com a VLAN 1 (PVID padrão): o driver não trata isso e a documentação que li não diz | |
| T5 | `show configuration commands \| match dhcp-server` | os dois blocos DHCP (VLAN10 e VLAN20) completos | |
| T6 | `show nat source rules` | regra 100, masquerade, saída eth0 | |
| T7 | `show ip route` | rota padrão aprendida pela eth0 | |
| T8 | `ping 8.8.8.8 count 3` | 3/3 | |
| T9 | `date` | hora local de Fortaleza (-03) | |
| T10 | SSH: no shell, `ss -ltn \| grep :22` | escutando em 192.168.10.1, não em 0.0.0.0 | |
| T11 | No PC: `ping 192.168.10.1` e `ssh <usuario>@192.168.10.1` | responde e entra (PC em 192.168.10.254, adaptador 2 na VMnet1) | |

Teste de ponta a ponta com a Kali: adaptador da Kali em VMnet1, `nmcli device connect eth0`. Esperado: IP entre 192.168.10.100 e .200 e gateway 192.168.10.1; ping ao gateway e a 8.8.8.8; **`nslookup google.com`** (no CHR esse passo ficou sem conferir no primeiro teste); depois `show nat source translations` no VyOS deve listar o tráfego da Kali. Teste opcional da VLAN 20: ligue o adaptador 3, outra VM no mesmo LAN Segment, DHCP em 192.168.20.100-.200.

## 6. O que me enviar
Cole como **texto** (não print):
1. Saída completa do `commit` (T1), com os erros, se houver, e a linha exata de qualquer erro de comentário `#`.
2. `show version` e a conferência de MACs (seção 2).
3. T2 a T11 e o resultado da Kali.
4. Se algo travou ou você voltou ao snapshot, em que etapa.
Leia tudo antes de colar: não deve haver senha, mas a conferência é sua.

Com isso eu corrijo o driver e passo cada item para "confirmado" ou "recusado pela VM", registrando a versão. Teste em VM não equivale a hardware real.

## Lembretes que o teste do CHR ensinou
- Não deixe IP temporário em `eth1`: se precisar de um, remova **antes** do `commit` (no CHR, o IP temporário esquecido derrubou o ping).
- Desligue a VM com `poweroff` (ou `reboot`) pelo sistema, não pelo botão da VMware.
- Depois de recriar a VM, o Windows reclama de "REMOTE HOST IDENTIFICATION HAS CHANGED": `ssh-keygen -R <ip>`, só porque você mesmo recriou a VM.
- Senha com `@` foi recusada sem causa determinada no CHR: prefira só letras e números no teste.
- Sem firewall de filtro: o script só faz NAT, como no CHR.
