-- Local disposable database only. Roles that Supabase Auth and PostgREST expect.
CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE ROLE service_role NOLOGIN BYPASSRLS;
CREATE ROLE supabase_auth_admin NOLOGIN;
CREATE ROLE authenticator LOGIN NOINHERIT PASSWORD 'local-only';
GRANT anon, authenticated, service_role TO authenticator;
CREATE SCHEMA auth;
