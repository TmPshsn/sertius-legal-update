# Database

PostgreSQL 15 or later. Three files:

- `schema.sql`: tables, views and functions. Can be run again on an existing database.
- `load.py`: copies the pipeline's files (`data/`) into the database. Run it after every pipeline run; it only adds what changed.
- `test_db.py`: checks a loaded database; everything it adds is rolled back.

```
pip install "psycopg[binary]"
export DATABASE_URL=postgresql://user:password@host:5432/dbname
python db/load.py
python db/test_db.py
```

The workflow runs `load.py` by itself once the repository has a secret named `DATABASE_URL`.

## What is in it

| Group | Tables |
|---|---|
| Pipeline output | `publication`, `assessment` (the compliance log, append-only), `entry`, `entry_text`, `entry_link`, `ruling_group`, `ruling_group_member`, `editorial_source`, `editorial_article`, `pipeline_run` |
| People | `organisation` (with the topics and levels that apply to it), `person` (roles external, internal, legal), `subscription` (language, frequency, length, topics, levels, consent, double opt-in, unsubscribe) |
| Editorial process | review fields on `entry`, `review_event` (audit trail), `edition`, `edition_entry`, `delivery` |

## Ready-made queries

- `select * from compliance_log where published_on between ... ` : every publication with the verdict in force, relevant or not.
- `select * from compliance_summary` : totals per month and topic.
- `select * from client_compliance_log(<organisation id>, '2026-10-01', '2026-10-31')` : the same log for one client, with a column saying whether each publication applies to it.
- `select * from edition_for(<person id>, <from>, <to>, <after deadline?>)` : the entries for one subscriber's edition, in their language, for their topics and levels. Before the review deadline only reviewed entries; after it, the rest as well.
- `select * from published_entry` : what the site may show.

## Rules the database enforces

- One verdict in force per publication; a change adds a row and retires the old one.
- One e-mail address per person, whatever the capitals.
- A subscriber receives nothing before confirming and nothing after unsubscribing.
- A rejected entry is never published; an entry edited by a person is not overwritten by the pipeline.
- No table is readable with a public key (row level security, no policies).
