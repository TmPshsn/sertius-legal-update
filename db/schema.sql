-- Sertius Legal Update: database schema (PostgreSQL 15 or later).
--
-- Three groups of tables:
--   1. what the pipeline produces: publications, the verdict on each one, entries, groups of rulings;
--   2. people: organisations, their profile, subscribers and staff, consent;
--   3. the editorial process: review of entries, editions, deliveries.
-- The file can be run again on an existing database: everything is "if not exists".

create extension if not exists citext;

-- ---------------------------------------------------------------- reference
create table if not exists topic (
  code        text primary key,
  name_en     text not null,
  name_nl     text not null,
  name_fr     text not null,
  position    int  not null default 0
);

create table if not exists source (
  code        text primary key,               -- eurlex, staatsblad, gwh, rvs, rvvb, cass, codex, wallex, council
  name        text not null,
  level       text,                           -- EU, BE, VL, BRU, WAL; null when the source spans levels
  url         text,
  official    boolean not null default true
);

-- ---------------------------------------------------------------- publications
-- One row per official publication collected, relevant or not.
create table if not exists publication (
  id            text primary key,             -- as in the pipeline: "eu:32026R2530", "rvs:265582", "sb:2026012345"
  source_code   text not null references source(code),
  level         text not null check (level in ('EU','BE','VL','BRU','WAL')),
  kind          text not null,                -- law, prop, case, guide
  published_on  date not null,
  title_nl      text,
  title_fr      text,
  title_en      text,
  url           text not null,
  reference     text,                         -- CELEX number, NUMAC, ruling number
  authority     text,
  official_text text,                         -- the stored text the verdict and the entry rest on
  collected_at  timestamptz not null default now(),
  extra         jsonb not null default '{}'
);
create index if not exists publication_date_idx   on publication (published_on desc);
create index if not exists publication_source_idx on publication (source_code, published_on desc);

-- ---------------------------------------------------------------- verdicts (the compliance log)
-- Append-only. A new test version adds a row and retires the previous one, so the log shows what
-- was decided, when, by which test and by what, also for publications found not relevant.
create table if not exists assessment (
  id              bigint generated always as identity primary key,
  publication_id  text not null references publication(id) on delete cascade,
  verdict         text not null check (verdict in ('relevant','not relevant','excluded')),
  decided_by      text not null,              -- 'rule', a model id, or 'person:<id>' for a manual decision
  basis           text not null default 'title' check (basis in ('title','full text','rule','manual')),
  test_version    int  not null,              -- version of the written test
  ruling_version  int,                        -- version of the stricter test for court rulings, when applied
  topics          text[] not null default '{}',
  reason          text not null default '',
  confidence      text check (confidence in ('high','medium','low')),
  ground          text,                       -- rulings: 'A' instrument of general application, 'B' point of law
  provision       text,                       -- rulings: the instrument annulled or the provision interpreted
  second_look     text,                       -- set when the writer, on the full text, found it not relevant after all
  assessed_on     date not null,
  is_current      boolean not null default true,
  recorded_at     timestamptz not null default now()
);
create unique index if not exists assessment_current_idx on assessment (publication_id) where is_current;
create index if not exists assessment_verdict_idx on assessment (verdict) where is_current;
create index if not exists assessment_topics_idx  on assessment using gin (topics);

-- ---------------------------------------------------------------- entries
create table if not exists person (
  id            bigint generated always as identity primary key,
  email         citext not null unique,
  first_name    text not null default '',
  last_name     text not null default '',
  role          text not null default 'external' check (role in ('external','internal','legal')),
  organisation_id bigint,
  created_at    timestamptz not null default now()
);

create table if not exists entry (
  id              text primary key,           -- "d-eu-32026r2530"
  publication_id  text references publication(id) on delete set null,
  entry_date      date not null,
  levels          text[] not null,
  kind            text not null,
  status          text not null default '',   -- In force, Adopted, Proposal, Ruling ...
  topics          text[] not null default '{}',
  scope           text,
  adopted_on      date,
  published_on    date,
  in_force_on     date,
  written_by      text,                       -- model id, or 'person:<id>'
  written_on      date,
  -- review by the legal department
  review_status   text not null default 'pending'
                  check (review_status in ('pending','approved','edited','rejected')),
  reviewed_by     bigint references person(id),
  reviewed_at     timestamptz,
  editorial_note  text,                       -- clarification added by the legal department, shown with the entry
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);
create index if not exists entry_date_idx   on entry (entry_date desc);
create index if not exists entry_topics_idx on entry using gin (topics);
create index if not exists entry_review_idx on entry (review_status);

create table if not exists entry_text (
  entry_id   text not null references entry(id) on delete cascade,
  lang       text not null check (lang in ('en','nl','fr')),
  headline   text not null,
  summary    text not null,                   -- the short version
  body       text not null,                   -- the long version
  primary key (entry_id, lang)
);

create table if not exists entry_link (
  entry_id   text not null references entry(id) on delete cascade,
  position   int  not null,
  label      text not null,
  url        text not null,
  official   boolean not null default true,   -- false: editorial context (law firm, publisher)
  primary key (entry_id, position)
);

-- every change to an entry by a person, for the audit trail
create table if not exists review_event (
  id         bigint generated always as identity primary key,
  entry_id   text not null references entry(id) on delete cascade,
  person_id  bigint references person(id),
  action     text not null check (action in ('approve','edit','reject','note','reopen')),
  note       text,
  at         timestamptz not null default now()
);

-- rulings that decide the same point of law: shown once, under the lead
create table if not exists ruling_group (
  id      bigint generated always as identity primary key,
  point   text not null
);
create table if not exists ruling_group_member (
  group_id        bigint not null references ruling_group(id) on delete cascade,
  publication_id  text   not null references publication(id) on delete cascade,
  is_lead         boolean not null default false,
  primary key (group_id, publication_id)
);
create unique index if not exists ruling_group_one_per_publication on ruling_group_member (publication_id);

-- ---------------------------------------------------------------- editorial context
create table if not exists editorial_source (
  url         text primary key,
  name        text not null,
  added_by    text,
  added_on    date,
  last_checked date,
  reachable   boolean
);
create table if not exists editorial_article (
  url         text primary key,
  source_url  text not null references editorial_source(url) on delete cascade,
  title       text not null,
  published_on date,
  topics      text[] not null default '{}'
);

-- ---------------------------------------------------------------- organisations and subscribers
create table if not exists organisation (
  id          bigint generated always as identity primary key,
  name        text not null unique,
  kind        text not null default 'client' check (kind in ('client','prospect','sertius')),
  -- what applies to this organisation: the basis of its own compliance log and edition
  topics      text[] not null default '{}',   -- empty: all topics
  levels      text[] not null default '{}',   -- empty: all levels
  created_at  timestamptz not null default now()
);
do $$ begin
  alter table person add constraint person_organisation_fk foreign key (organisation_id) references organisation(id) on delete set null;
exception when duplicate_object then null; end $$;

create table if not exists subscription (
  person_id     bigint primary key references person(id) on delete cascade,
  language      text not null default 'nl' check (language in ('en','nl','fr')),
  frequency     text not null default 'weekly' check (frequency in ('daily','weekly','monthly')),
  length        text not null default 'short' check (length in ('micro','short','long')),
  topics        text[] not null default '{}', -- empty: all
  levels        text[] not null default '{}', -- empty: all
  consent_contact boolean not null default false,  -- may Sertius contact this person about its services
  consent_text  text,                         -- the wording agreed to, as shown at sign-up
  requested_at  timestamptz not null default now(),
  confirmed_at  timestamptz,                  -- double opt-in: null until the link in the confirmation mail is used
  unsubscribed_at timestamptz,
  token         uuid not null default gen_random_uuid()  -- in confirmation and unsubscribe links
);
create unique index if not exists subscription_token_idx on subscription (token);

-- ---------------------------------------------------------------- editions and deliveries
create table if not exists edition (
  id            bigint generated always as identity primary key,
  frequency     text not null check (frequency in ('daily','weekly','monthly')),
  period_start  date not null,
  period_end    date not null,
  review_deadline timestamptz,                -- after this moment unreviewed entries go out, marked as such
  status        text not null default 'open' check (status in ('open','sending','sent')),
  sent_at       timestamptz,
  unique (frequency, period_start)
);
create table if not exists edition_entry (
  edition_id  bigint not null references edition(id) on delete cascade,
  entry_id    text   not null references entry(id) on delete cascade,
  reviewed    boolean not null,               -- state at the moment of sending
  primary key (edition_id, entry_id)
);
create table if not exists delivery (
  id            bigint generated always as identity primary key,
  edition_id    bigint not null references edition(id) on delete cascade,
  person_id     bigint not null references person(id) on delete cascade,
  entries       int not null,
  provider_id   text,                         -- message id of the mailing engine
  status        text not null default 'queued' check (status in ('queued','sent','bounced','failed')),
  sent_at       timestamptz,
  unique (edition_id, person_id)
);

-- ---------------------------------------------------------------- pipeline runs and cost
create table if not exists pipeline_run (
  id          bigint generated always as identity primary key,
  ran_at      timestamptz not null,
  step        text not null,                  -- collect, assess, write, group
  items       int,
  api_calls   int,
  input_tokens  bigint,
  output_tokens bigint,
  usd         numeric(10,4),
  details     jsonb not null default '{}',
  unique (ran_at, step)
);

-- ================================================================ views
-- The compliance log: every publication with the verdict in force.
create or replace view compliance_log with (security_invoker = true) as
select p.id as publication_id, p.published_on, p.level, s.name as source, p.kind,
       coalesce(p.title_nl, p.title_fr, p.title_en) as title, p.url,
       a.verdict, a.topics, a.reason, a.confidence, a.decided_by, a.basis,
       a.test_version, a.ruling_version, a.provision, a.second_look, a.assessed_on,
       e.id as entry_id, e.review_status
from publication p
join source s on s.code = p.source_code
left join assessment a on a.publication_id = p.id and a.is_current
left join entry e on e.publication_id = p.id;

-- What the site and the newsletter may show: relevant, written, not rejected, not a later member of a group.
create or replace view published_entry with (security_invoker = true) as
select e.*, (e.review_status in ('approved','edited')) as reviewed
from entry e
join assessment a on a.publication_id = e.publication_id and a.is_current and a.verdict = 'relevant'
where e.review_status <> 'rejected'
  and not exists (select 1 from ruling_group_member m
                  where m.publication_id = e.publication_id and not m.is_lead
                    and exists (select 1 from ruling_group_member l join entry le on le.publication_id = l.publication_id
                                where l.group_id = m.group_id and l.is_lead));

-- Totals per month and topic, for a compliance statement by topic.
create or replace view compliance_summary with (security_invoker = true) as
select date_trunc('month', p.published_on)::date as month, t.code as topic,
       count(*) filter (where a.verdict = 'relevant')     as relevant,
       count(*) filter (where a.verdict = 'not relevant') as not_relevant,
       count(*) filter (where a.verdict = 'excluded')     as excluded
from publication p
join assessment a on a.publication_id = p.id and a.is_current
left join lateral unnest(case when cardinality(a.topics) = 0 then array[null::text] else a.topics end) as t(code) on true
group by 1, 2;

-- ================================================================ functions
-- The compliance log of one organisation over a period: every publication evaluated, the verdict,
-- and whether it applies to that organisation given its topics and levels.
create or replace function client_compliance_log(org bigint, date_from date, date_to date)
returns table (published_on date, level text, source text, title text, url text, verdict text,
               topics text[], reason text, applies boolean, assessed_on date, entry_id text)
language sql stable as $$
  select c.published_on, c.level, c.source, c.title, c.url, c.verdict, c.topics, c.reason,
         c.verdict = 'relevant'
           and (cardinality(o.topics) = 0 or c.topics && o.topics)
           and (cardinality(o.levels) = 0 or c.level = any (o.levels)) as applies,
         c.assessed_on, c.entry_id
  from compliance_log c, organisation o
  where o.id = org and c.published_on between date_from and date_to
  order by c.published_on desc, c.publication_id
$$;

-- The entries for one subscriber's edition: period, topics, levels; unreviewed entries only after the deadline.
create or replace function edition_for(person bigint, date_from date, date_to date, after_deadline boolean default false)
returns table (entry_id text, entry_date date, levels text[], kind text, topics text[], reviewed boolean,
               headline text, summary text, body text, editorial_note text)
language sql stable as $$
  select e.id, e.entry_date, e.levels, e.kind, e.topics, e.reviewed,
         coalesce(t.headline, en.headline), coalesce(t.summary, en.summary), coalesce(t.body, en.body), e.editorial_note
  from subscription s
  join published_entry e on e.entry_date between date_from and date_to
  left join entry_text t  on t.entry_id = e.id and t.lang = s.language
  left join entry_text en on en.entry_id = e.id and en.lang = 'en'
  where s.person_id = person and s.confirmed_at is not null and s.unsubscribed_at is null
    and (e.reviewed or after_deadline)
    and (cardinality(s.topics) = 0 or e.topics && s.topics)
    and (cardinality(s.levels) = 0 or e.levels && s.levels)
  order by e.entry_date desc, e.id
$$;

-- ================================================================ access
-- Nothing in this database is public. On a hosted service that puts an API in front of the database
-- (Supabase does), row level security without any policy closes every table to the public keys; the
-- pipeline and the review screen connect with the service key or as the owner, which is not affected.
do $$
declare t text;
begin
  for t in select tablename from pg_tables where schemaname = 'public' and tablename in
    ('topic','source','publication','assessment','person','entry','entry_text','entry_link','review_event','ruling_group',
     'ruling_group_member','editorial_source','editorial_article','organisation','subscription','edition','edition_entry',
     'delivery','pipeline_run')
  loop
    execute format('alter table %I enable row level security', t);
  end loop;
end $$;
