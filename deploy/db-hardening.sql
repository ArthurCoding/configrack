-- ConfigRack: usuário da aplicação com o mínimo de privilégio no PostgreSQL (pilar 6).
--
-- Ideia: o dono das tabelas (netconfig, do docker-compose) só cria o esquema. A aplicação roda com outro usuário,
-- netconfig_app, que lê e grava dados mas não altera estrutura: não cria nem derruba tabela ou gatilho, não faz
-- TRUNCATE e, no audit_log, só lê e insere. Assim nem a aplicação invadida apaga a trilha de auditoria.
--
-- Ordem:
--   1. Suba a aplicação uma vez com o dono (DATABASE_URL com netconfig) para criar tabelas e o gatilho do audit_log.
--      Repita este passo sempre que uma versão nova trouxer tabela ou coluna nova.
--   2. Rode este arquivo como o dono:   psql -U netconfig -d netconfig -f deploy/db-hardening.sql
--   3. Defina a senha (nunca no arquivo):   psql -U netconfig -d netconfig -c "\password netconfig_app"
--   4. No .env da aplicação: DATABASE_URL=postgresql+psycopg://netconfig_app:SENHA@HOST:5432/netconfig e DB_INIT=off
--      (DB_INIT=off faz a aplicação pular a criação de tabelas, que o netconfig_app não tem direito de fazer).
-- Pode rodar mais de uma vez.

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'netconfig_app') THEN
    CREATE ROLE netconfig_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
  END IF;
END $$;

-- Ninguém além do dono cria objetos no esquema (no PostgreSQL 15+ isso já é o padrão; aqui fica explícito).
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO netconfig_app;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM netconfig_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON users, topologies, topology_versions, devices, metrics TO netconfig_app;
GRANT SELECT, INSERT, DELETE ON device_events TO netconfig_app;  -- sem UPDATE: evento não se altera; DELETE só ao excluir o equipamento
GRANT SELECT, INSERT ON audit_log TO netconfig_app;  -- sem UPDATE, DELETE e TRUNCATE: trilha só de inserção
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO netconfig_app;

GRANT SELECT, INSERT, DELETE ON firewall_events TO netconfig_app;
