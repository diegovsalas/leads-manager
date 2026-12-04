-- Pieza 1: seguimiento con IA (2026-12-04). Idempotente: se puede correr
-- más de una vez. Correr en Supabase con psql ANTES del push.
alter table leads add column if not exists proximo_paso text;

create table if not exists lead_contactos (
    id               uuid primary key default gen_random_uuid(),
    lead_id          uuid not null references leads(id) on delete cascade,
    usuario_id       uuid references usuarios(id),
    canal            varchar(20) not null
                     check (canal in ('llamada','whatsapp','correo','visita','otro')),
    resumen          text not null,
    proximo_paso     text,
    proximo_contacto timestamptz,
    fecha            timestamptz not null default now()
);

create index if not exists ix_lead_contactos_lead_fecha
    on lead_contactos (lead_id, fecha desc);
