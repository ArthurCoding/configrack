<img src="app/static/logo.svg" alt="ConfigRack" width="236">

# ConfigRack

Projeto de automação para redes: modelagem de topologia, validação, geração de configuração e
acompanhamento dos equipamentos. A ferramenta não aplica nada no equipamento: o script é revisado
e aplicado por uma pessoa.

Desenvolvido com apoio de inteligência artificial.

## Fabricantes

| Gerador | Teste em máquina virtual |
|---|---|
| MikroTik RouterOS v7 | Sim (CHR) |
| VyOS | Sim |
| Cisco IOS XE (ISR 1000) | Não (configuração analisada com Batfish) |
| Fortinet FortiOS | Não (configuração analisada com Batfish) |
| Palo Alto PAN-OS | Não |
| Sophos SFOS (documentação oficial incompleta) | Não |
| Ubiquiti EdgeOS | Não |
| Huawei AR (VRP) | Não |

Nenhum foi testado em equipamento físico. No MikroTik CHR e no VyOS, o laboratório do CI (`.github/workflows/lab.yml`)
aplica o script gerado numa máquina virtual e confirma que a VLAN 20 não alcança a VLAN 10.
A importação de configuração existente lê o export do MikroTik.
Antes de aplicar no MikroTik, dá para comparar o script com o export atual: o que ele cria, o que altera e onde a
importação pararia por algo já existir. No Cisco, a comparação confere só o hostname e as interfaces de VLAN.
Fontes usadas: `docs/fontes-oficiais.md`.

## Como rodar

```
pip install -r requirements.txt
python scripts/iniciar.py
```

Detalhes em `LEIA-ME.md`. Testes: `python -m pytest -q`.

## Licença

MIT. Veja `LICENSE`.
