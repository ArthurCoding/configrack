# Export FICTÍCIO para testes (endereços RFC 1918, nomes inventados). Não veio de equipamento de cliente.
# 2026-12-11 by RouterOS 7.16
/interface bridge
add name=bridge vlan-filtering=yes
/interface vlan
add interface=bridge name=vlan10 vlan-id=10 comment=gerencia
add interface=bridge name=vlan20 vlan-id=20
add interface=bridge name=vlan30 vlan-id=30
/interface bridge port
add bridge=bridge interface=ether2 pvid=10
add bridge=bridge interface=ether3 pvid=20
add bridge=bridge interface=ether4 pvid=30
add bridge=bridge interface=ether5
/interface bridge vlan
add bridge=bridge tagged=bridge,ether5 vlan-ids=10,20,30
/interface list member
add interface=ether1 list=WAN
/ip address
add address=192.168.10.1/24 interface=vlan10
add address=192.168.20.1/24 interface=vlan20
add address=192.168.30.1/24 interface=vlan30
/ip dhcp-server
add interface=vlan20 name=dhcp20
add interface=vlan30 name=dhcp30
/ip dns
set allow-remote-requests=yes
/ip service
set telnet disabled=yes
/system identity
set name="Loja Exemplo Core"
