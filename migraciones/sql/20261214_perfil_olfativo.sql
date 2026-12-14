-- Perfil olfativo de aromatexbusiness.com.mx (2026-12-14). Idempotente.
alter table leads add column if not exists web_lead_id varchar(100);
create unique index if not exists leads_web_lead_id_key on leads (web_lead_id);
