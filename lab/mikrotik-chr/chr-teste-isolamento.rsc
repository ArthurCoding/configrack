# MikroTik RouterOS v7 - gerado por ConfigRack
# Equipamento: CHR-LAB
# Referencia (VLAN filtering): MikroTik Docs - Bridge VLAN Table
# ATENCAO: aplique a partir da VLAN de gerencia ou do console. As restricoes de servico abaixo
# bloqueiam Winbox/SSH fora da sub-rede de gerencia.

/system identity set name="CHR-LAB"
/system clock set time-zone-autodetect=no time-zone-name="America/Fortaleza"

# --- Hardening ---
# Este script NAO cria usuario nem senha (o RouterOS pede a senha de forma
# interativa e o import aborta). Crie o admin no console, digitando a senha la:
#   /user add name=netadmin group=full
/ip service set winbox address="192.168.10.0/24"
/ip service set ssh address="192.168.10.0/24"
/ip service set api,api-ssl,ftp,telnet,www disabled=yes
:do { /ip service set reverse-proxy disabled=yes } on-error={}

# --- Bridge (VLAN filtering so e ativado no final) ---
/interface bridge add name=bridge-lan vlan-filtering=no frame-types=admit-only-vlan-tagged ingress-filtering=yes comment="Bridge Principal"
/interface bridge port
add bridge=bridge-lan interface=ether2 pvid=10 ingress-filtering=yes frame-types=admit-only-untagged-and-priority-tagged comment="Acesso V10"
add bridge=bridge-lan interface=ether3 pvid=20 ingress-filtering=yes frame-types=admit-only-untagged-and-priority-tagged comment="Acesso V20"
add bridge=bridge-lan interface=ether4 ingress-filtering=yes frame-types=admit-only-vlan-tagged comment="Tronco"

/interface bridge vlan
add bridge=bridge-lan vlan-ids=10 tagged=bridge-lan,ether4 untagged=ether2 comment="GERENCIA"
add bridge=bridge-lan vlan-ids=20 tagged=bridge-lan,ether4 untagged=ether3 comment="SERVIDORES"

/interface vlan
add interface=bridge-lan name=vlan10 vlan-id=10 comment="GERENCIA"
add interface=bridge-lan name=vlan20 vlan-id=20 comment="SERVIDORES"

/ip address
add address=192.168.10.1/24 interface=vlan10 comment="GERENCIA"
add address=192.168.20.1/24 interface=vlan20 comment="SERVIDORES"

# --- DHCP (pool .100-.200 em /24) ---
/ip pool add name=pool-vlan10 ranges=192.168.10.100-192.168.10.200
/ip dhcp-server add name=dhcp-vlan10 interface=vlan10 address-pool=pool-vlan10 disabled=no
/ip dhcp-server network add address=192.168.10.0/24 gateway=192.168.10.1 dns-server=1.1.1.1,8.8.8.8 comment="GERENCIA"
/ip pool add name=pool-vlan20 ranges=192.168.20.100-192.168.20.200
/ip dhcp-server add name=dhcp-vlan20 interface=vlan20 address-pool=pool-vlan20 disabled=no
/ip dhcp-server network add address=192.168.20.0/24 gateway=192.168.20.1 dns-server=1.1.1.1,8.8.8.8 comment="SERVIDORES"

# --- WAN e NAT ---
:if ([:len [/ip dhcp-client find interface=ether1]] = 0) do={ /ip dhcp-client add interface=ether1 comment="WAN Internet" disabled=no }
/ip firewall nat add chain=srcnat out-interface=ether1 action=masquerade comment="NAT Internet"

# --- Isolamento entre VLANs (firewall de filtro) ---
# As regras entram no FIM da lista. Se o equipamento ja tiver regras de forward (ex.: configuracao padrao),
# confira com /ip firewall filter print que nenhuma regra accept generica fica antes destas.
/interface list add name=CONFIGRACK-VLANS comment="ConfigRack: VLANs internas"
/interface list member add list=CONFIGRACK-VLANS interface=vlan10
/interface list member add list=CONFIGRACK-VLANS interface=vlan20
/ip firewall filter add chain=forward action=accept connection-state=established,related,untracked comment="ConfigRack: conexoes ja estabelecidas"
/ip firewall filter add chain=forward action=drop connection-state=invalid comment="ConfigRack: descarta invalidos"
/ip firewall filter add chain=forward action=accept in-interface=vlan10 out-interface-list=CONFIGRACK-VLANS comment="ConfigRack: gerencia alcanca todas as VLANs"
/ip firewall filter add chain=forward action=drop in-interface-list=CONFIGRACK-VLANS out-interface-list=CONFIGRACK-VLANS comment="ConfigRack: isolamento entre VLANs"

# --- Ativa VLAN filtering ---
/interface bridge set bridge-lan vlan-filtering=yes
