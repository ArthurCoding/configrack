#!/usr/bin/env bash
# Laboratório automático do MikroTik CHR no runner do GitHub Actions.
# Sobe o CHR no QEMU, aplica o script gerado pelo ConfigRack (topologia de lab/mikrotik-chr com isolamento) e prova,
# com dois "clientes" Linux (network namespaces) nas portas de acesso, os testes I1 a I6 de lab/mikrotik-chr/README.md,
# e depois o monitoramento real M1 a M6 (lab/ci/monitor_lab.py) desligando e religando a VM.
# Saída: lab-resultado/ (logs, script aplicado, regras) e o resumo do job. Sai com erro no primeiro teste reprovado.
set -euo pipefail
VERSAO_CHR="${VERSAO_CHR:-7.23.8}"
OUT="$PWD/lab-resultado"; mkdir -p "$OUT"
SENHA="lab$(python3 -c 'import secrets, string; print("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20)))')"   # só letras e números (achado do diário de 31/10)
resumo() { echo "$1" | tee -a "$OUT/resumo.md"; }
passo() { echo "::group::$1"; }
fim() { echo "::endgroup::"; }
CONSOLE="python3 lab/ci/console.py"

passo "Aceleração"
ACEL="tcg"
if [ -e /dev/kvm ]; then
  echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm.rules >/dev/null
  sudo udevadm control --reload-rules && sudo udevadm trigger --name-match=kvm || true
  [ -w /dev/kvm ] && ACEL="kvm"
fi
echo "Aceleração: $ACEL"; fim

passo "Script gerado pelo ConfigRack (isolamento ligado)"
python3 - <<'PY' > "$OUT/chr-lab-isolamento.rsc"
import json
from app.drivers import DRIVERS
from app.models import Config
cfg = json.load(open("lab/mikrotik-chr/topologia-lab.json"))
cfg["isolate_vlans"] = True
print(DRIVERS["mikrotik"].generate(Config(**cfg)), end="")
PY
wc -l "$OUT/chr-lab-isolamento.rsc"; fim

passo "Imagem do CHR $VERSAO_CHR"
curl -fsSL -o chr.zip "https://download.mikrotik.com/routeros/$VERSAO_CHR/chr-$VERSAO_CHR.img.zip"
unzip -o -q chr.zip && mv "chr-$VERSAO_CHR.img" chr.img && ls -lh chr.img; fim

passo "Rede do laboratório: ether2 = VLAN 10 (gerência), ether3 = VLAN 20, ether4 = tronco sem cliente"
for p in 2 3 4; do
  sudo ip tuntap add "tap$p" mode tap user "$USER"; sudo ip link set "tap$p" up
done
for p in 2 3; do
  sudo ip link add "br$p" type bridge; sudo ip link set "br$p" up
  sudo ip link set "tap$p" master "br$p"
  sudo ip netns add "h$p"
  sudo ip link add "v$p" type veth peer name "c$p"
  sudo ip link set "v$p" master "br$p" up
  sudo ip link set "c$p" netns "h$p"
done
sudo sysctl -qw net.bridge.bridge-nf-call-iptables=0 2>/dev/null || true
sudo ip netns exec h2 ip addr add 192.168.10.50/24 dev c2
sudo ip netns exec h3 ip addr add 192.168.20.50/24 dev c3
for h in h2 h3; do sudo ip netns exec $h ip link set lo up; done
sudo ip netns exec h2 ip link set c2 up; sudo ip netns exec h3 ip link set c3 up
sudo ip netns exec h2 ip route add default via 192.168.10.1
sudo ip netns exec h3 ip route add default via 192.168.20.1
fim

passo "Sobe o CHR"
QEMU=(qemu-system-x86_64 -machine accel=$ACEL -m 512 -smp 1 -drive file=chr.img,format=raw,if=ide
  -netdev user,id=n1,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-net-pci,netdev=n1,mac=52:54:00:00:00:01
  -netdev tap,id=n2,ifname=tap2,script=no,downscript=no -device virtio-net-pci,netdev=n2,mac=52:54:00:00:00:02
  -netdev tap,id=n3,ifname=tap3,script=no,downscript=no -device virtio-net-pci,netdev=n3,mac=52:54:00:00:00:03
  -netdev tap,id=n4,ifname=tap4,script=no,downscript=no -device virtio-net-pci,netdev=n4,mac=52:54:00:00:00:04
  -serial tcp:127.0.0.1:4555,server,nowait -display none -daemonize -pidfile qemu.pid)
"${QEMU[@]}"
{ echo "cd $(printf '%q' "$PWD")"; printf '%q ' "${QEMU[@]}"; echo; } > liga-chr.sh   # o teste do monitor religa a VM com o mesmo disco
$CONSOLE primeiro-login "$SENHA"
$CONSOLE comando "$SENHA" "/system resource print" | tee "$OUT/recurso.txt"
$CONSOLE comando "$SENHA" "/interface ethernet print" | tee "$OUT/interfaces.txt"
fim

passo "Copia o script por SCP (pela WAN, antes de o script restringir o SSH) e aplica pelo console"
SSHOPT=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10)
for i in $(seq 1 30); do
  sshpass -p "$SENHA" scp "${SSHOPT[@]}" -P 2222 "$OUT/chr-lab-isolamento.rsc" admin@127.0.0.1:lab.rsc && break
  sleep 5
done
$CONSOLE comando "$SENHA" "/export file=antes"
sshpass -p "$SENHA" scp "${SSHOPT[@]}" -P 2222 admin@127.0.0.1:antes.rsc "$OUT/export-antes.rsc"
python3 lab/ci/compare_lab.py antes "$OUT/export-antes.rsc" | tee -a "$OUT/resumo.md"
$CONSOLE comando "$SENHA" "/file print" | tee "$OUT/arquivos.txt"
grep -q "lab.rsc" "$OUT/arquivos.txt" || { resumo "❌ o script não chegou ao CHR"; exit 1; }
# sem verbose: o RouterOS só imprime "Script file loaded and executed successfully" no modo normal
$CONSOLE comando "$SENHA" "/import file-name=lab.rsc" 300 | tee "$OUT/import.txt"
grep -q "Script file loaded and executed successfully" "$OUT/import.txt" || { resumo "❌ import falhou (veja import.txt)"; exit 1; }
resumo "✅ /import do script gerado: executado com sucesso no CHR $VERSAO_CHR ($ACEL)"
fim

sleep 10
falhou=0
teste() {  # nome, esperado (passa|bloqueia), comando
  local nome="$1" esperado="$2"; shift 2
  if "$@" >>"$OUT/testes.log" 2>&1; then r=passa; else r=bloqueia; fi
  if [ "$r" = "$esperado" ]; then resumo "✅ $nome ($r)"; else resumo "❌ $nome: esperado $esperado, obtido $r"; falhou=1; fi
}
passo "Testes de isolamento (I3 a I5) e de gerência"
teste "I3 VLAN 20 alcança o próprio gateway" passa sudo ip netns exec h3 ping -c3 -W2 192.168.20.1
# I4 + I6: o ping falhar não basta; o contador da regra de isolamento do roteador precisa subir durante o teste
contador() { $CONSOLE comando "$SENHA" ':put [/ip firewall filter get [find comment="ConfigRack: isolamento entre VLANs"] packets]' | grep -E '^[0-9]+$' | tail -1; }
antes=$(contador)
teste "I4 VLAN 20 NÃO alcança cliente da VLAN 10" bloqueia sudo ip netns exec h3 ping -c3 -W2 192.168.10.50
depois=$(contador)
if [[ "$antes" =~ ^[0-9]+$ && "$depois" =~ ^[0-9]+$ && "$depois" -gt "$antes" ]]; then
  resumo "✅ I6 o bloqueio foi da regra \"isolamento entre VLANs\" (contador $antes → $depois pacotes)"
else
  resumo "❌ I6 contador da regra de isolamento não subiu (antes '$antes', depois '$depois')"; falhou=1
fi
teste "I5 gerência (VLAN 10) alcança cliente da VLAN 20" passa sudo ip netns exec h2 ping -c3 -W2 192.168.20.50
# O RouterOS aceita a conexão TCP e só então recusa quem está fora de "address": o teste lê a saudação "SSH-".
teste "SSH do roteador responde para a gerência" passa sudo ip netns exec h2 timeout 8 bash -c 'exec 3<>/dev/tcp/192.168.10.1/22; head -c 4 <&3 | grep -q SSH-'
teste "SSH do roteador recusado para a VLAN 20" bloqueia sudo ip netns exec h3 timeout 8 bash -c 'exec 3<>/dev/tcp/192.168.20.1/22; head -c 4 <&3 | grep -q SSH-'
teste "VLAN 20 sai para a internet pelo NAT (TCP 80)" passa sudo ip netns exec h3 timeout 8 bash -c '</dev/tcp/1.1.1.1/80'
fim

passo "I1 e I2: regras de isolamento na ordem e VLANs na lista"
$CONSOLE comando "$SENHA" ':foreach r in=[/ip firewall filter find chain=forward] do={:put ("REGRA|" . [/ip firewall filter get $r action] . "|" . [/ip firewall filter get $r comment])}' | tee "$OUT/i1-regras-forward.txt"
regras=$(grep -E '^REGRA\|' "$OUT/i1-regras-forward.txt" | cut -d'|' -f2- | tr -d '\r' | paste -sd';' - || true)
esperado='accept|ConfigRack: conexoes ja estabelecidas;drop|ConfigRack: descarta invalidos;accept|ConfigRack: gerencia alcanca todas as VLANs;drop|ConfigRack: isolamento entre VLANs'
if [ "$regras" = "$esperado" ]; then
  resumo "✅ I1 chain forward com as 4 regras ConfigRack, nesta ordem, e nenhuma regra antes delas"
else
  resumo "❌ I1 regras da chain forward diferentes do esperado: '$regras'"; falhou=1
fi
$CONSOLE comando "$SENHA" ':foreach m in=[/interface list member find list=CONFIGRACK-VLANS] do={:put ("MEMBRO|" . [/interface list member get $m interface])}' | tee "$OUT/i2-lista-vlans.txt"
membros=$(grep -E '^MEMBRO\|' "$OUT/i2-lista-vlans.txt" | cut -d'|' -f2 | tr -d '\r' | sort | paste -sd' ' - || true)
if [ "$membros" = "vlan10 vlan20" ]; then
  resumo "✅ I2 vlan10 e vlan20 na lista CONFIGRACK-VLANS"
else
  resumo "❌ I2 membros da lista CONFIGRACK-VLANS: '$membros' (esperado vlan10 e vlan20)"; falhou=1
fi
fim

passo "Evidência no roteador (I1, I2, I6)"
$CONSOLE comando "$SENHA" "/ip firewall filter print stats" | tee "$OUT/firewall-stats.txt"
$CONSOLE comando "$SENHA" "/interface list member print" | tee "$OUT/interface-list.txt"
$CONSOLE comando "$SENHA" "/ip service print" | tee "$OUT/servicos.txt"
fim

passo "Comparação com o export real (C1 a C3)"
$CONSOLE comando "$SENHA" "/export file=depois"
no_h2() { sudo ip netns exec h2 sshpass -p "$SENHA" scp "${SSHOPT[@]}" "$@"; }   # o SSH agora só aceita a gerência
no_h2 admin@192.168.10.1:depois.rsc "$OUT/export-depois.rsc"
python3 lab/ci/compare_lab.py depois "$OUT/export-depois.rsc" | tee -a "$OUT/resumo.md" || falhou=1
python3 lab/ci/compare_lab.py repetir > "$OUT/repetir.rsc"
no_h2 "$OUT/repetir.rsc" admin@192.168.10.1:repetir.rsc
$CONSOLE comando "$SENHA" "/import file-name=repetir.rsc" 300 | tee "$OUT/repetir.txt"
python3 lab/ci/compare_lab.py confere "$OUT/repetir.txt" | tee -a "$OUT/resumo.md" || falhou=1
fim

passo "Monitoramento real (M1 a M6): o runner entra na VLAN de gerência e o ConfigRack monitora o CHR"
sudo ip addr add 192.168.10.60/24 dev br2
python3 lab/ci/monitor_lab.py "$OUT" "$PWD/liga-chr.sh" "$PWD/qemu.pid" || falhou=1
fim

kill "$(cat qemu.pid)" 2>/dev/null || true
cat "$OUT/resumo.md" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
exit $falhou
