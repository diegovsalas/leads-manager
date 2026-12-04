-- Unidad por formulario de Meta (2026-12-04). Idempotente.
create table if not exists meta_formularios (
    form_id        varchar(40) primary key,
    marca          varchar(80) not null,
    fecha_creacion timestamptz not null default now()
);
