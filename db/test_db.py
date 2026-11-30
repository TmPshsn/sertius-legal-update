"""Checks the database against a loaded copy of the data. Everything it adds is rolled back.

    DATABASE_URL=... python db/load.py && DATABASE_URL=... python db/test_db.py
"""
import os, sys

import psycopg

url = os.environ.get("DATABASE_URL") or sys.exit("DATABASE_URL is not set")
ok = True


def check(name, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(("ok   " if cond else "FAIL ") + name + (("  " + str(detail)) if detail != "" else ""))


with psycopg.connect(url) as con, con.cursor() as cur:
    def one(sql, *args):
        cur.execute(sql, args)
        return cur.fetchone()[0]

    # --- the log is complete: one verdict in force per publication
    pubs = one("select count(*) from publication")
    check("every publication has exactly one verdict in force", one("select count(*) from assessment where is_current") == pubs, pubs)
    check("no publication has two verdicts in force",
          one("select count(*) from (select publication_id from assessment where is_current group by 1 having count(*) > 1) x") == 0)
    check("every published entry rests on a relevant publication",
          one("select count(*) from published_entry e join assessment a on a.publication_id = e.publication_id and a.is_current where a.verdict <> 'relevant'") == 0)
    check("every published entry has an English text and an official link",
          one("select count(*) from published_entry e where not exists (select 1 from entry_text t where t.entry_id = e.id and t.lang = 'en') "
              "or not exists (select 1 from entry_link l where l.entry_id = e.id and l.official)") == 0)
    check("in a group of rulings only the lead is published",
          one("select count(*) from published_entry e join ruling_group_member m on m.publication_id = e.publication_id where not m.is_lead "
              "and exists (select 1 from ruling_group_member l join entry le on le.publication_id = l.publication_id where l.group_id = m.group_id and l.is_lead)") == 0)

    # --- history: a changed verdict is added, the old one kept
    pid = one("select publication_id from assessment where is_current and verdict = 'not relevant' limit 1")
    cur.execute("update assessment set is_current = false where publication_id = %s and is_current", (pid,))
    cur.execute("insert into assessment (publication_id,verdict,decided_by,basis,test_version,reason,assessed_on) "
                "values (%s,'relevant','person:1','manual',4,'overruled by the legal department',current_date)", (pid,))
    check("a changed verdict keeps the earlier one in the log", one("select count(*) from assessment where publication_id = %s", pid) == 2)
    check("the log shows the new verdict", one("select verdict from compliance_log where publication_id = %s", pid) == "relevant")
    try:
        with con.transaction():
            cur.execute("insert into assessment (publication_id,verdict,decided_by,test_version,assessed_on) values (%s,'excluded','rule',4,current_date)", (pid,))
        check("a second verdict in force is refused", False)
    except psycopg.errors.UniqueViolation:
        check("a second verdict in force is refused", True)

    # --- organisations, subscribers, editions
    cur.execute("insert into organisation (name, topics, levels) values ('Test client', '{soil}', '{VL}') returning id")
    org = cur.fetchone()[0]
    cur.execute("insert into person (email, first_name, last_name, organisation_id) values ('An@Example.org','An','Peeters',%s) returning id", (org,))
    an = cur.fetchone()[0]
    cur.execute("insert into person (email, role) values ('legal@example.org','legal') returning id")
    legal = cur.fetchone()[0]
    try:
        with con.transaction():
            cur.execute("insert into person (email) values ('an@example.org')")
        check("the same address in other capitals is refused", False)
    except psycopg.errors.UniqueViolation:
        check("the same address in other capitals is refused", True)
    cur.execute("insert into subscription (person_id, language, frequency, length, topics, levels) values (%s,'nl','weekly','short','{soil}','{VL}')", (an,))
    q = "select count(*) from edition_for(%s, '2026-01-01', '2026-12-31', %s)"
    check("an unconfirmed subscriber gets nothing", one(q, an, True) == 0)
    cur.execute("update subscription set confirmed_at = now() where person_id = %s", (an,))
    before = one(q, an, False)
    after = one(q, an, True)
    check("before the review deadline only reviewed entries go out", before == 0, before)
    check("after the deadline unreviewed entries go out as well", after > 0, after)
    check("the edition respects topic and level",
          one("select count(*) from edition_for(%s,'2026-01-01','2026-12-31',true) where not (topics && '{soil}' and levels && '{VL}')", an) == 0)
    check("the edition comes in the subscriber's language",
          one("select count(*) from edition_for(%s,'2026-01-01','2026-12-31',true) e join entry_text t on t.entry_id = e.entry_id and t.lang = 'nl' where e.headline = t.headline", an) == after)
    eid = one("select entry_id from edition_for(%s,'2026-01-01','2026-12-31',true) limit 1", an)
    cur.execute("update entry set review_status='approved', reviewed_by=%s, reviewed_at=now(), editorial_note='Check your permit conditions.' where id=%s", (legal, eid))
    cur.execute("insert into review_event (entry_id, person_id, action) values (%s,%s,'approve')", (eid, legal))
    check("an approved entry goes out before the deadline, with its note",
          one("select count(*) from edition_for(%s,'2026-01-01','2026-12-31',false) where entry_id = %s and editorial_note is not null", an, eid) == 1)
    cur.execute("update entry set review_status='rejected' where id=%s", (eid,))
    check("a rejected entry never goes out", one("select count(*) from edition_for(%s,'2026-01-01','2026-12-31',true) where entry_id = %s", an, eid) == 0)
    cur.execute("update subscription set unsubscribed_at = now() where person_id = %s", (an,))
    check("an unsubscribed person gets nothing", one(q, an, True) == 0)

    # --- the client's own compliance log
    cur.execute("select count(*), count(*) filter (where applies), count(*) filter (where verdict <> 'relevant') "
                "from client_compliance_log(%s, '2026-10-01', '2026-10-31')", (org,))
    total, applies, rejected = cur.fetchone()
    check("the client log lists every publication of the period", total == one("select count(*) from publication where published_on between '2026-10-01' and '2026-10-31'"), total)
    check("it marks what applies to the client and shows what was set aside", 0 < applies < total and rejected > 0, (applies, rejected))
    con.rollback()

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
