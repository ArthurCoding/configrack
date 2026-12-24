#!/usr/bin/env bash
# Laboratório automático do VyOS no runner do GitHub Actions (V1 a V5 da issue #13).
# Instala o VyOS (ISO rolling oficial) num disco virtual, aplica pelo console o script gerado pelo ConfigRack
# (topologia de lab/vyos com isolamento) e prova, com dois clientes Linux (network namespaces) que pegam IP por DHCP:
#   V1 DHCP na VLAN 10 · V2 DNS · V3 navegação pela NAT · V4 rota padrão depois do reboot · V5 isolamento entre VLANs
# Saída: lab-resultado-vyos/ (logs, script aplicado, regras) e o resumo do job.
set -euo pipefail
OUT="$PWD/lab-resultado-vyos"; mkdir -p "$OUT"
SENHA="lab$(python3 -c 'import secrets, string; print("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20)))')"
resumo() { echo "$1" | tee -a "$OUT/resumo.md"; }
passo() { echo "::group::$1"; }
fim() { echo "::endgroup::"; }
CONSOLE="python3 lab/ci/vyos_console.py"
falhou=0

passo "Aceleração"
ACEL="tcg"
if [ -e /dev/kvm ]; then
  echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm.rules >/dev/null
  sudo udevadm control --reload-rules && sudo udevadm trigger --name-match=kvm || true
  [ -w /dev/kvm ] && ACEL="kvm"
fi
echo "Aceleração: $ACEL"; fim

passo "Script gerado pelo ConfigRack (isolamento ligado)"
python3 - <<'PY' > "$OUT/vyos-lab-isolamento.conf"
import json
from app.drivers import DRIVERS
from app.models import Config
cfg = json.load(open("lab/vyos/topologia-lab.json"))
cfg["isolate_vlans"] = True
print(DRIVERS["vyos"].generate(Config(**cfg)), end="")
PY
grep -c '^set ' "$OUT/vyos-lab-isolamento.conf"; fim

passo "ISO oficial do VyOS (rolling, vyos/vyos-nightly-build)"
VERSAO_VYOS="${VERSAO_VYOS:-}"
if [ -z "$VERSAO_VYOS" ]; then
  VERSAO_VYOS=$(gh release view -R vyos/vyos-nightly-build --json tagName -q .tagName)
fi
CHAVE_ROLLING="RWSIhkR/dkM2DSaBRniv/bbbAf8hmDqdbOEmgXkf1RxRoxzodgKcDyGq"  # docs.vyos.io > Installation > Minisign verification
rm -rf iso-dl && mkdir iso-dl
gh release download "$VERSAO_VYOS" -R vyos/vyos-nightly-build -D iso-dl --pattern '*generic-amd64.iso' --pattern '*generic-amd64.iso.minisig'
mv iso-dl/*generic-amd64.iso vyos.iso && mv iso-dl/*generic-amd64.iso.minisig vyos.iso.minisig
ls -lh vyos.iso
# assinatura oficial conferida ANTES de qualquer leitura da imagem
minisign -V -P "$CHAVE_ROLLING" -m vyos.iso -x vyos.iso.minisig | tee "$OUT/assinatura.txt"
# kernel, initrd e grub.cfg extraídos em espaço de usuário (bsdtar), sem montar a ISO no kernel do runner
rm -rf iso && mkdir iso && bsdtar -xf vyos.iso -C iso live boot/grub/grub.cfg
ls -l iso/live/
cp -L "$(ls iso/live/vmlinuz* | head -1)" vmlinuz; cp -L "$(ls iso/live/initrd* | head -1)" initrd.img
# parâmetros do boot live tirados do grub.cfg da ISO (não do loopback.cfg, que usa ${iso_path}), com o console na serial
ARGS=$(grep -hoE '^\s*linux\s+/live/vmlinuz.*' iso/boot/grub/grub.cfg | head -1 \
  | sed -E 's#^\s*linux\s+/live/vmlinuz\S*\s*##; s#console=[^ ]+##g; s#findiso=[^ ]+##g; s#\s+# #g' || true)
[ -n "$ARGS" ] || ARGS="boot=live components hostname=vyos username=live nopersistence noautologin nonetworking union=overlay net.ifnames=0 biosdevname=0"
echo "Versão: $VERSAO_VYOS"; echo "Parâmetros: $ARGS"
resumo "VyOS $VERSAO_VYOS ($ACEL), assinatura minisign oficial conferida"
fim

passo "Rede do laboratório: eth1 = VLAN 10 (gerência), eth2 = VLAN 20, eth3 = tronco sem cliente"
for p in 1 2 3; do
  sudo ip tuntap add "vtap$p" mode tap user "$USER"; sudo ip link set "vtap$p" up
done
for p in 1 2; do
  ns="v$p"
  sudo ip link add "vbr$p" type bridge; sudo ip link set "vbr$p" up
  sudo ip link set "vtap$p" master "vbr$p"
  sudo ip netns add "$ns"
  sudo ip link add "vh$p" type veth peer name "vc$p"
  sudo ip link set "vh$p" master "vbr$p" up
  sudo ip link set "vc$p" netns "$ns"
  sudo ip netns exec "$ns" ip link set lo up
  sudo ip netns exec "$ns" ip link set "vc$p" up
  sudo mkdir -p "/etc/netns/$ns" && sudo touch "/etc/netns/$ns/resolv.conf"
done
sudo sysctl -qw net.bridge.bridge-nf-call-iptables=0 2>/dev/null || true
cat > udhcpc.sh <<'SH'
#!/bin/sh
# script do cliente DHCP (busybox udhcpc): aplica o que o VyOS ofereceu e guarda a concessão para o teste
case "$1" in
  bound|renew)
    ip addr flush dev "$interface"
    ip addr add "$ip/${mask:-24}" dev "$interface"
    gw="${router%% *}"
    [ -n "$gw" ] && ip route replace default via "$gw" dev "$interface"
    : > "/etc/netns/$NS/resolv.conf"
    for d in $dns; do echo "nameserver $d" >> "/etc/netns/$NS/resolv.conf"; done
    echo "ip=$ip mask=$mask router=$gw dns=$dns lease=$lease" > "$LEASE"
    ;;
esac
SH
chmod +x udhcpc.sh
fim

QEMU_BASE=(qemu-system-x86_64 -machine accel=$ACEL -m 2048 -smp 2
  -drive file=disco.qcow2,format=qcow2,if=virtio
  -netdev user,id=n0,hostfwd=tcp:127.0.0.1:2223-:22 -device virtio-net-pci,netdev=n0,mac=52:54:00:00:10:00
  -netdev tap,id=n1,ifname=vtap1,script=no,downscript=no -device virtio-net-pci,netdev=n1,mac=52:54:00:00:10:01
  -netdev tap,id=n2,ifname=vtap2,script=no,downscript=no -device virtio-net-pci,netdev=n2,mac=52:54:00:00:10:02
  -netdev tap,id=n3,ifname=vtap3,script=no,downscript=no -device virtio-net-pci,netdev=n3,mac=52:54:00:00:10:03
  -serial tcp:127.0.0.1:4556,server,nowait -display none -daemonize -pidfile vyos.pid)
desliga() { local pid; pid=$(cat vyos.pid); kill "$pid"; while kill -0 "$pid" 2>/dev/null; do sleep 1; done; sleep 2; }

passo "Instala o VyOS no disco virtual (install image pelo console)"
qemu-img create -f qcow2 disco.qcow2 8G >/dev/null
"${QEMU_BASE[@]}" -cdrom vyos.iso -kernel vmlinuz -initrd initrd.img -append "$ARGS console=ttyS0,115200"
$CONSOLE instalar vyos "$SENHA" | tee "$OUT/instalacao.txt"
desliga
resumo "✅ install image no disco virtual"
fim

passo "Boot pelo disco e aplica o script gerado"
"${QEMU_BASE[@]}" -boot c
$CONSOLE comando "$SENHA" "show version" 1500 | tee "$OUT/versao.txt"
if $CONSOLE configurar "$SENHA" "$OUT/vyos-lab-isolamento.conf" > "$OUT/aplicacao.txt" 2>&1; then
  resumo "✅ script gerado aplicado pelo console: $(grep -c '^set ' "$OUT/vyos-lab-isolamento.conf") linhas set, commit e save sem erro"
else
  tail -40 "$OUT/aplicacao.txt"; resumo "❌ o script gerado teve erro no VyOS (veja aplicacao.txt)"; exit 1
fi
fim

# o FRR instala a rota com grupo de próximo salto: "default nhid 23 via 10.0.2.2 dev eth0 proto dhcp ..."
rota_padrao() {
  local r
  r=$($CONSOLE comando "$SENHA" "ip route show default" | tee -a "$OUT/rotas.txt" | grep -E '^default ' | head -1 || true)
  [ -n "$r" ] || r=$($CONSOLE comando "$SENHA" "show ip route 0.0.0.0/0" | tee -a "$OUT/rotas.txt" | grep -E 'via [0-9.]+' | head -1 || true)
  echo "$r"
}

passo "Rota padrão depois do commit (achado T7 de 15/11)"
sleep 15
rota=$(rota_padrao)
if [ -n "$rota" ]; then
  resumo "✅ rota padrão presente logo depois do commit ($rota)"
else
  resumo "⚠️ rota padrão ausente depois do commit (mesmo achado T7 de 15/11); aplicado o que o script orienta: renew dhcp interface eth0"
  $CONSOLE comando "$SENHA" "renew dhcp interface eth0" | tee -a "$OUT/rota.txt"
  sleep 15; rota=$(rota_padrao)
  [ -n "$rota" ] && resumo "✅ rota padrão depois do renew ($rota)" || { resumo "❌ sem rota padrão mesmo depois do renew"; falhou=1; }
fi
fim

teste() {  # nome, esperado (passa|bloqueia), comando
  local nome="$1" esperado="$2"; shift 2
  if "$@" >>"$OUT/testes.log" 2>&1; then r=passa; else r=bloqueia; fi
  if [ "$r" = "$esperado" ]; then resumo "✅ $nome ($r)"; else resumo "❌ $nome: esperado $esperado, obtido $r"; falhou=1; fi
}
dhcp() {  # namespace, interface
  sudo env NS="$1" LEASE="$OUT/concessao-$1.txt" ip netns exec "$1" busybox udhcpc -i "$2" -n -q -t 10 -T 3 -s "$PWD/udhcpc.sh"
}

passo "V1: cliente da VLAN 10 recebe IP por DHCP"
if dhcp v1 vc1 >>"$OUT/testes.log" 2>&1; then
  cat "$OUT/concessao-v1.txt"
  ip1=$(sed -E 's/.*ip=([0-9.]+).*/\1/' "$OUT/concessao-v1.txt")
  if [[ "$ip1" =~ ^192\.168\.10\.(1[0-9][0-9]|200)$ ]] && grep -q "router=192.168.10.1 " "$OUT/concessao-v1.txt"; then
    resumo "✅ V1 DHCP na VLAN 10: $ip1, gateway 192.168.10.1 ($(sed -E 's/.*(dns=[^l]*).*/\1/' "$OUT/concessao-v1.txt"))"
  else
    resumo "❌ V1 concessão fora do esperado: $(cat "$OUT/concessao-v1.txt")"; falhou=1
  fi
else
  resumo "❌ V1 o cliente da VLAN 10 não recebeu IP por DHCP"; exit 1
fi
dhcp v2 vc2 >>"$OUT/testes.log" 2>&1 || true
ip2=$(sed -E 's/.*ip=([0-9.]+).*/\1/' "$OUT/concessao-v2.txt" 2>/dev/null || true)
[ -n "$ip2" ] && resumo "✅ cliente da VLAN 20 recebeu $ip2 por DHCP" || { resumo "❌ cliente da VLAN 20 sem DHCP"; falhou=1; }
fim

passo "V2 e V3: DNS e navegação pela NAT"
teste "V2 nslookup google.com pelo DNS que o DHCP entregou" passa sudo ip netns exec v1 timeout 15 busybox nslookup google.com
teste "V3 cliente navega pela NAT (HTTP example.com)" passa sudo ip netns exec v1 timeout 20 curl -fsS -o /dev/null http://example.com/
teste "V2 na VLAN 20: nslookup google.com" passa sudo ip netns exec v2 timeout 15 busybox nslookup google.com
teste "V3 na VLAN 20: navega pela NAT" passa sudo ip netns exec v2 timeout 20 curl -fsS -o /dev/null http://example.com/
fim

contador40() { $CONSOLE comando "$SENHA" "sudo nft list ruleset" | grep 'FWD-filter-40' | grep -oE 'packets [0-9]+' | head -1 | awk '{print $2}' || true; }

passo "V5: isolamento entre VLANs (regra 40) e gerência alcança todas"
antes=$(contador40)
teste "V5 VLAN 20 NÃO alcança cliente da VLAN 10" bloqueia sudo ip netns exec v2 ping -c3 -W2 "$ip1"
depois=$(contador40)
if [[ "$antes" =~ ^[0-9]+$ && "$depois" =~ ^[0-9]+$ && "$depois" -gt "$antes" ]]; then
  resumo "✅ V5 o bloqueio foi da regra 40 \"isolamento entre VLANs\" (contador $antes → $depois pacotes)"
else
  resumo "❌ V5 contador da regra 40 não subiu (antes '$antes', depois '$depois')"; falhou=1
fi
teste "gerência (VLAN 10) alcança cliente da VLAN 20" passa sudo ip netns exec v1 ping -c3 -W2 "$ip2"
teste "SSH do VyOS responde no IP de gerência" passa sudo ip netns exec v1 timeout 8 bash -c 'exec 3<>/dev/tcp/192.168.10.1/22; head -c 4 <&3 | grep -q SSH-'
teste "SSH do VyOS não escuta no gateway da VLAN 20" bloqueia sudo ip netns exec v2 timeout 8 bash -c 'exec 3<>/dev/tcp/192.168.20.1/22; head -c 4 <&3 | grep -q SSH-'
teste "SSH do VyOS não escuta na WAN (eth0, porta 22 encaminhada do runner)" bloqueia timeout 8 bash -c 'exec 3<>/dev/tcp/127.0.0.1/2223; head -c 4 <&3 | grep -q SSH-'
fim

passo "Evidência no VyOS"
$CONSOLE comando "$SENHA" "show configuration commands" > "$OUT/configuracao.txt" || true
$CONSOLE comando "$SENHA" "show firewall ipv4 forward filter" > "$OUT/firewall.txt" || true
$CONSOLE comando "$SENHA" "show nat source rules" > "$OUT/nat.txt" || true
fim

passo "V4: reinicia o VyOS e confere a rota padrão e a navegação"
$CONSOLE reiniciar "$SENHA"
sleep 20
$CONSOLE comando "$SENHA" "show system uptime" 1500 | tee "$OUT/depois-do-reboot.txt"
sleep 20
rota=$(rota_padrao)
if [ -n "$rota" ]; then
  resumo "✅ V4 depois do reboot a rota padrão volta sozinha ($rota)"
else
  resumo "❌ V4 sem rota padrão depois do reboot"; falhou=1
fi
teste "V3 de novo depois do reboot: cliente da VLAN 10 navega pela NAT" passa sudo ip netns exec v1 timeout 20 curl -fsS -o /dev/null http://example.com/
fim

desliga || true
cat "$OUT/resumo.md" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
exit $falhou
