-- Leads de Google Ads, formulario dentro del anuncio (2026-12-14). Idempotente.
-- El valor del enum va aparte, fuera de transacción (ver nota al darlo a Diego).
alter table leads add column if not exists google_lead_id varchar(100);
alter table leads add column if not exists google_campaign_id varchar(40);
create unique index if not exists leads_google_lead_id_key on leads (google_lead_id);

create table if not exists google_ads_conexiones (
    id               uuid primary key default gen_random_uuid(),
    nombre           varchar(200) not null,
    marca            varchar(80) not null,
    clave_hash       varchar(64) not null unique,
    clave_fin        varchar(8) not null,
    activa           boolean not null default true,
    leads_recibidos  integer not null default 0,
    ultimo_lead_at   timestamptz,
    ultima_prueba_at timestamptz,
    fecha_creacion   timestamptz not null default now()
);
