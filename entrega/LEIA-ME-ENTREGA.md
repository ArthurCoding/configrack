# ConfigRack: instalação da versão de entrega

Para rodar no notebook do auditor ou numa VM do cliente. Funciona em Linux, macOS e Windows com Docker
(Docker Engine ou Docker Desktop). Não precisa de Python nem de internet depois de copiar o pacote.

O app fica acessível **só na própria máquina** (`http://127.0.0.1:8000`). Para outras pessoas acessarem pela rede,
use o `nginx.conf` deste pacote com HTTPS e troque `COOKIE_SECURE` para `true`.

## 1. Conferir e carregar a imagem

Na pasta do pacote:

```
sha256sum -c SHA256SUMS.txt          # Windows (PowerShell): Get-FileHash .\netconfig-pro-*-imagem.tar.gz
docker load -i netconfig-pro-<versão>-imagem.tar.gz
```

## 2. Gerar as chaves desta instalação (uma vez só)

O `.env` guarda a chave que assina as sessões e a que cifra os autenticadores (MFA). Crie-o já com acesso só para você:

```
# Linux e macOS
(umask 077; docker run --rm netconfig-pro:<versão> python -m app.chaves > .env)

# Windows (PowerShell)
docker run --rm netconfig-pro:<versão> python -m app.chaves | Out-File -Encoding ascii .env
icacls .env /inheritance:r /grant:r "${env:USERNAME}:(R,W)"
```

Não envie o `.env` a ninguém. Gerar de novo troca as chaves: os autenticadores já cadastrados deixam de valer e as
sessões abertas caem. Por isso o `.env` faz parte do backup (seção "Backup e restauração").

## 3. Subir

```
docker compose up -d
docker compose ps        # espere o estado "healthy"
```

## 4. Criar o administrador

```
docker compose exec app python -m app.cli admin admin
```

Digite a senha (mínimo 12 caracteres). Aparece um endereço `otpauth://...`: cadastre no app autenticador do celular
(Google Authenticator ou Microsoft Authenticator). Ele aparece uma vez só.

## 5. Usar

Abra `http://127.0.0.1:8000`, entre com `admin`, a senha e o código de 6 dígitos.
Fluxo de auditoria: **Topologia → Importar config MikroTik** (arquivo do `/export`), confira as recomendações, marque a
VLAN de gerência, ligue o isolamento se for o caso, **Salvar versão**, depois **Gerar configuração** → score →
**Baixar** e **Baixar relatório do auditor**.

Nada é aplicado no equipamento: o ConfigRack gera o script e o relatório para revisão.

## Parar, atualizar e apagar

- Parar: `docker compose down` (os dados ficam no volume).
- Atualizar: `docker load` da versão nova, ajuste `NCP_VERSAO` no `compose.yml` (ou exporte a variável) e `docker compose up -d`.
- Apagar tudo, inclusive os dados: `docker compose down -v`.

## Backup e restauração

Guarde **o banco e o `.env` juntos**, no mesmo lugar protegido. Sem o `TOTP_ENC_KEY` do `.env` original, nenhum usuário
com MFA consegue entrar no banco restaurado.

Fazer backup (pode ser com o app rodando: o comando usa a cópia consistente do próprio SQLite):

```
mkdir -p backup                                             # Windows: New-Item -ItemType Directory -Force backup
docker compose exec app python -m app.backup salvar         # mostra o caminho, ex.: /dados/backup-20261211-153000.db
docker compose cp app:/dados/backup-20261211-153000.db ./backup/netconfig.db
cp .env ./backup/.env                                       # Windows: Copy-Item .env .\backup\.env
```

Restaurar (máquina nova, depois de `down -v` ou para voltar a um ponto anterior). **A restauração é feita com o app
parado**, e o `.env` só é trocado depois que o banco foi aceito, para nunca deixar banco e chaves desencontrados:

1. Instalação nova: `docker compose up -d` (cria o container e o volume). Depois, em qualquer caso: `docker compose stop app`
2. `docker compose cp ./backup/netconfig.db app:/dados/restaurar.db`
3. `docker compose run --rm app python -m app.backup restaurar /dados/restaurar.db`
   (confere o arquivo e o esquema, guarda o banco atual em `/dados/antes-de-restaurar-*.db`, derruba todas as sessões,
   registra a restauração na auditoria e troca os arquivos de uma vez). Se ele recusar, nada mudou: corrija e repita.
4. Só agora coloque o `.env` do backup na pasta do pacote e troque a linha `JWT_SECRET` por uma nova
   (`docker run --rm netconfig-pro:<versão> python -m app.chaves` mostra uma; copie apenas essa linha).
   O `TOTP_ENC_KEY` precisa ser o do backup; o `JWT_SECRET` novo é uma segunda garantia contra sessões antigas.
5. `docker compose up -d` e entre com um usuário que já existia, com senha e código do autenticador. O login grava no
   banco, então também confirma que o arquivo restaurado aceita escrita. Se o MFA falhar, o `TOTP_ENC_KEY` não é o do
   backup.

Se o banco atual estiver danificado (o comando avisa que ele não abre), troque o `JWT_SECRET` e repita o passo 3 com
`--banco-atual-danificado` no fim: o arquivo danificado é guardado como está em `/dados/antes-de-restaurar-danificado-*`.

## Acesso pela rede (opcional)

Por padrão só a própria máquina acessa. Para outras pessoas usarem, instale o nginx no host com o `nginx.conf` deste
pacote (HTTPS obrigatório), troque `COOKIE_SECURE=false` por `true` no `.env` e, no `compose.yml`, descomente:

```
    environment:
      FORWARDED_ALLOW_IPS: 172.31.250.1
```

Isso faz o app usar o endereço real de cada pessoa (limite de tentativas de login e trilha de auditoria por cliente),
confiando no cabeçalho do proxy apenas quando a conexão chega pelo gateway da rede do compose, que é o caminho do nginx
do host. Sem essa linha, o app ignora o cabeçalho e todos os acessos aparecem com o endereço do gateway.

Limite desse modo: qualquer programa rodando na própria máquina consegue acessar a porta 8000 direto e informar um
endereço de cliente falso (o que afeta só o limite de tentativas e a trilha de auditoria; senha e MFA continuam
exigidos). Use em máquina dedicada, sem outros usuários locais. Na dúvida, deixe a linha comentada.

## Segurança do container

Roda como usuário sem privilégio, com sistema de arquivos só de leitura (grava apenas em `/dados` e `/tmp`),
sem capacidades extras do kernel e publicado só em `127.0.0.1`.
