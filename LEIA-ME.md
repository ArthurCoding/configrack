# ConfigRack: como abrir no seu computador

**Sem instalar nada (navegador):** no GitHub, botão **Code → Codespaces → Create codespace on main**. As dependências
se instalam sozinhas. Quando abrir, rode `python scripts/iniciar.py` no terminal do Codespace e clique em
**Abrir no Navegador** no aviso da porta 8000. Use só dados fictícios no codespace e pare-o quando terminar
(a conta gratuita tem cota mensal).

Você precisa de **Python 3.11 ou mais novo** (python.org). Nada mais.
Abra o terminal (ou PowerShell) dentro desta pasta e rode:

```bash
# 1. Instala dependências (só na primeira vez)
pip install -r requirements.txt

# 2. Inicia o servidor (cria .env, banco, admin + QR code TOTP)
python scripts/iniciar.py
```

Na primeira execução o script:
1. Cria o arquivo `.env` com chaves aleatórias (`JWT_SECRET`, `TOTP_ENC_KEY`)
2. Cria o banco SQLite (`configrack.db`)
3. Pede a senha do administrador (usuário `admin`, mínimo 12 caracteres)
4. **Mostra QR code no terminal** + chave TOTP (base32) para cadastrar no autenticador
   (Google Authenticator, Microsoft Authenticator, Authy, 1Password, Bitwarden... → "Inserir chave de configuração")
5. A chave aparece **uma vez só** — cadastre no app antes de apertar Enter

Depois é só abrir: **http://127.0.0.1:8000/**
- Usuário: `admin`
- Senha: a que você definiu
- Código: 6 dígitos do seu autenticador

Para parar: `Ctrl+C`. Da próxima vez, só `python scripts/iniciar.py` (usa `.env` e banco existentes).

---

## Dicas de uso

- **Aba Topologia**: já vem um exemplo carregado. Arraste VLANs nas portas, clique **Validar**.
- **Aba Gerar configuração**: escolha o vendor e clique **Gerar**. Palo Alto e Sophos pedem a "Zona" em cada VLAN.
- **Importar config MikroTik** (botão na aba Topologia): escolha o arquivo do `/export` do RouterOS v7 → topologia montada + recomendações.
- **Comparar com o que está em uso** (fim da aba Gerar configuração, com MikroTik escolhido): envie o arquivo do `/export` atual.
  Mostra conflitos, o que o script altera, o que cria e o que continua no equipamento. O script nunca remove nada: ele foi feito
  para equipamento sem VLANs configuradas, e com conflitos a importação para no meio.
- **Baixar relatório do auditor** (botão na aba Gerar configuração): HTML com o score de hardening de todos os vendors (pronto para imprimir/PDF).
- **Aba Equipamentos**: cadastre o IP de um equipamento que este computador alcança e clique **Verificar agora**. A verificação
  só abre uma conexão TCP na porta informada (22 por padrão). A disponibilidade aparece na aba **Painel**.
- **Visão 3D**: botão "Ver em 3D" na aba Topologia (Three.js, roda no navegador).
- Nada é aplicado em equipamento real: você só copia ou baixa o resultado.

---

## Produção (fora do escopo local)

- Proxy reverso com TLS: `deploy/nginx.conf` (ajuste `server_name` e certificados)
- Banco PostgreSQL + PgBouncer: `docker-compose.yml` + `deploy/db-hardening.sql`
- Variáveis de ambiente: `COOKIE_SECURE=true`, `DB_POOL_MODE=external`, etc.
- Versão de entrega em Docker (sem Python na máquina): `entrega/LEIA-ME-ENTREGA.md`; gerada por `.github/workflows/release.yml`

---

## Documentação técnica

- `docs/fontes-oficiais.md` — referências oficiais de cada vendor/driver
