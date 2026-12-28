-- 0001_candidate_intake.sql
-- Minimum operational schema for Careers by Musharraf candidate intake.
-- Prepared for the preferred Supabase (PostgreSQL) backend; the current production
-- deployment stores the same record shape in a private Vercel Blob store
-- (see careers-web/server/lib/blobstore.js — field-for-field compatible).
--
-- Security model:
--   * RLS is enabled on every table with NO policies for anon/authenticated roles,
--     so the public API key cannot read or write candidate data.
--   * Only the service role (server-side Vercel function) can access rows.
--   * Résumés live in a PRIVATE storage bucket; downloads use short-lived signed URLs.
--
-- Run:  supabase db push   (or paste into the SQL editor)
-- Rollback: drop schema objects listed at the bottom (see supabase/README.md).

create extension if not exists "pgcrypto";

-- ---------- shared trigger: updated_at ----------
create or replace function public.set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end $$;

-- ---------- registrations ----------
create table if not exists public.candidate_intakes (
  id                    uuid primary key default gen_random_uuid(),
  reference             text not null unique,                 -- opaque MK-C-XXXXXX
  status                text not null default 'new' check (status in (
                          'new','under_review','shortlisted','waitlist','missing_info',
                          'authorization_pending','ready_for_import','imported','closed')),
  full_name             text not null,
  email                 text not null,
  email_norm            text not null,                        -- lower(trim(email)); unique among active rows
  phone                 text not null,
  city                  text not null,
  country               text not null,
  employment_status     text not null,
  years_experience      numeric(4,1) not null check (years_experience between 0 and 50),
  current_role          text not null default '',
  desired_roles         text not null,
  work_arrangement      text not null check (work_arrangement in ('Remote','Hybrid','On-site','Flexible')),
  linkedin              text not null default '',
  github                text not null default '',
  portfolio             text not null default '',
  source                text not null default 'website',
  submission_id_hash    text not null unique,                 -- sha256(submission_id) = idempotency key
  email_confirmation    jsonb not null default '{"status":"pending"}'::jsonb,
  import_state          jsonb not null default '{"state":"not_imported"}'::jsonb,
  meta                  jsonb not null default '{}'::jsonb,
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),
  closed_at             timestamptz
);
comment on table public.candidate_intakes is 'One row per website registration. Opaque reference is the only public identifier.';

-- one active registration per email address (closed rows may re-register later)
create unique index if not exists candidate_intakes_email_active_uidx
  on public.candidate_intakes (email_norm) where status <> 'closed';
create index if not exists candidate_intakes_status_idx on public.candidate_intakes (status, created_at desc);
create index if not exists candidate_intakes_created_idx on public.candidate_intakes (created_at desc);

drop trigger if exists trg_candidate_intakes_updated on public.candidate_intakes;
create trigger trg_candidate_intakes_updated before update on public.candidate_intakes
  for each row execute function public.set_updated_at();

-- ---------- profile facts ----------
create table if not exists public.candidate_profiles (
  id                    uuid primary key default gen_random_uuid(),
  intake_id             uuid not null unique references public.candidate_intakes(id) on delete cascade,
  candidate_id          text unique,                           -- local workspace id (MK-0001..), set after import
  target_roles          text[] not null default '{}',
  seniority_band        text not null default '',
  preferred_locations   text[] not null default '{}',
  salary_expectation    text not null default '',
  notice_period         text not null default '',
  work_authorization    text not null default '',               -- candidate-approved fact only; never inferred
  skills                text[] not null default '{}',
  summary               text not null default '',
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now()
);
drop trigger if exists trg_candidate_profiles_updated on public.candidate_profiles;
create trigger trg_candidate_profiles_updated before update on public.candidate_profiles
  for each row execute function public.set_updated_at();

-- ---------- documents (metadata only; bytes stay in private storage) ----------
create table if not exists public.candidate_documents (
  id                    uuid primary key default gen_random_uuid(),
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  kind                  text not null default 'resume' check (kind in ('resume','cover_letter','other')),
  filename              text not null,
  content_type          text not null check (content_type in (
                          'application/pdf',
                          'application/vnd.openxmlformats-officedocument.wordprocessingml.document')),
  size_bytes            integer not null check (size_bytes > 0 and size_bytes <= 5242880),
  storage_bucket        text not null default 'candidate-documents',
  storage_path          text not null unique,                  -- randomized name, never the original filename
  checksum_sha256       text not null default '',
  deleted_at            timestamptz,
  created_at            timestamptz not null default now()
);
create index if not exists candidate_documents_intake_idx on public.candidate_documents (intake_id) where deleted_at is null;

-- ---------- consent history (append-only) ----------
create table if not exists public.candidate_consents (
  id                    uuid primary key default gen_random_uuid(),
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  consent_version       text not null,
  granted               boolean not null,
  scope                 text not null default 'registration',   -- registration != application authorization
  granted_at            timestamptz not null default now(),
  ip_hash               text not null default '',               -- salted sha256, never the raw IP
  user_agent            text not null default '',
  note                  text not null default ''
);
create index if not exists candidate_consents_intake_idx on public.candidate_consents (intake_id, granted_at desc);

-- ---------- status history (append-only audit of the review lifecycle) ----------
create table if not exists public.candidate_status_history (
  id                    bigserial primary key,
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  from_status           text,
  to_status             text not null,
  actor                 text not null default 'operator',
  detail                text not null default '',
  created_at            timestamptz not null default now()
);
create index if not exists candidate_status_history_intake_idx on public.candidate_status_history (intake_id, created_at desc);

-- ---------- operator notes ----------
create table if not exists public.candidate_operator_notes (
  id                    bigserial primary key,
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  author                text not null default 'operator',
  note                  text not null check (char_length(note) between 1 and 2000),
  created_at            timestamptz not null default now()
);
create index if not exists candidate_operator_notes_intake_idx on public.candidate_operator_notes (intake_id, created_at desc);

-- ---------- imports into the local automation workspace ----------
create table if not exists public.candidate_imports (
  id                    bigserial primary key,
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  candidate_id          text not null unique,                   -- MK-000X workspace id (idempotency)
  imported_at           timestamptz not null default now(),
  imported_by           text not null default 'operator',
  authorization_status  text not null default 'pending' check (authorization_status in ('pending','approved','declined')),
  live_apply_allowed    boolean not null default false,
  schedule_enabled      boolean not null default false,
  note                  text not null default ''
);

-- ---------- interviews / offers / outcomes (minimal manual tracking) ----------
create table if not exists public.candidate_interviews (
  id                    bigserial primary key,
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  company               text not null,
  role_title            text not null default '',
  scheduled_at          timestamptz,
  completed             boolean not null default false,
  outcome               text not null default '',               -- advanced / rejected / no_response / withdrawn
  notes                 text not null default '',
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now()
);
drop trigger if exists trg_candidate_interviews_updated on public.candidate_interviews;
create trigger trg_candidate_interviews_updated before update on public.candidate_interviews
  for each row execute function public.set_updated_at();

create table if not exists public.candidate_offers (
  id                    bigserial primary key,
  intake_id             uuid not null references public.candidate_intakes(id) on delete cascade,
  company               text not null,
  role_title            text not null default '',
  received_at           date,
  accepted              boolean not null default false,
  joining_completed     boolean not null default false,
  notes                 text not null default '',
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now()
);
drop trigger if exists trg_candidate_offers_updated on public.candidate_offers;
create trigger trg_candidate_offers_updated before update on public.candidate_offers
  for each row execute function public.set_updated_at();

create table if not exists public.candidate_outcomes (
  intake_id             uuid primary key references public.candidate_intakes(id) on delete cascade,
  registration_date     date,
  onboarding_date       date,
  campaign_start_date   date,
  applications_submitted integer not null default 0 check (applications_submitted >= 0),
  recruiter_responses   integer not null default 0 check (recruiter_responses >= 0),
  interviews_scheduled  integer not null default 0 check (interviews_scheduled >= 0),
  interviews_completed  integer not null default 0 check (interviews_completed >= 0),
  offers_received       integer not null default 0 check (offers_received >= 0),
  offer_accepted        boolean not null default false,
  joining_completed     boolean not null default false,
  candidate_feedback    text not null default '',
  referral_source       text not null default '',
  updated_at            timestamptz not null default now()
);
drop trigger if exists trg_candidate_outcomes_updated on public.candidate_outcomes;
create trigger trg_candidate_outcomes_updated before update on public.candidate_outcomes
  for each row execute function public.set_updated_at();

-- ---------- audit events (append-only, privacy-safe) ----------
create table if not exists public.audit_events (
  id                    bigserial primary key,
  occurred_at           timestamptz not null default now(),
  actor                 text not null default 'system',
  event                 text not null,                          -- intake.created / operator.status / resume.link …
  intake_id             uuid references public.candidate_intakes(id) on delete set null,
  request_id            text not null default '',
  detail                jsonb not null default '{}'::jsonb      -- no PII: reference/hashes/counts only
);
create index if not exists audit_events_time_idx on public.audit_events (occurred_at desc);
create index if not exists audit_events_intake_idx on public.audit_events (intake_id, occurred_at desc);

-- ---------- access control ----------
alter table public.candidate_intakes          enable row level security;
alter table public.candidate_profiles         enable row level security;
alter table public.candidate_documents        enable row level security;
alter table public.candidate_consents         enable row level security;
alter table public.candidate_status_history   enable row level security;
alter table public.candidate_operator_notes   enable row level security;
alter table public.candidate_imports          enable row level security;
alter table public.candidate_interviews       enable row level security;
alter table public.candidate_offers           enable row level security;
alter table public.candidate_outcomes         enable row level security;
alter table public.audit_events               enable row level security;

-- No policies for anon/authenticated → all access goes through the server-side
-- service role (Vercel function). Revoke the API roles explicitly as belt and braces.
revoke all on public.candidate_intakes, public.candidate_profiles, public.candidate_documents,
  public.candidate_consents, public.candidate_status_history, public.candidate_operator_notes,
  public.candidate_imports, public.candidate_interviews, public.candidate_offers,
  public.candidate_outcomes, public.audit_events from anon, authenticated;

-- Private bucket for résumés (bytes never public). 5 MB limit, PDF + DOCX only.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('candidate-documents', 'candidate-documents', false, 5242880,
        array['application/pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document'])
on conflict (id) do nothing;

-- ---------- retention / deletion helpers ----------
-- Retention policy (owner-operated, not automatic): registrations kept while the
-- candidate is active; closed registrations are deleted after 12 months; audit
-- events are kept 24 months with PII-free detail. A deletion request deletes the
-- intake row (cascade), the storage object, and appends one audit event.
create or replace function public.purge_closed_intakes(older_than interval default '12 months')
returns integer language plpgsql security definer as $$
declare n integer;
begin
  with gone as (
    delete from public.candidate_intakes
    where status = 'closed' and coalesce(closed_at, updated_at) < now() - older_than
    returning 1
  ) select count(*) into n from gone;
  return n;
end $$;
revoke all on function public.purge_closed_intakes(interval) from anon, authenticated;

-- Rollback:
--   drop function if exists public.purge_closed_intakes(interval);
--   drop table if exists public.audit_events, public.candidate_outcomes, public.candidate_offers,
--     public.candidate_interviews, public.candidate_imports, public.candidate_operator_notes,
--     public.candidate_status_history, public.candidate_consents, public.candidate_documents,
--     public.candidate_profiles, public.candidate_intakes cascade;
--   drop function if exists public.set_updated_at();
