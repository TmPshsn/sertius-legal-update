"""Loads the pipeline's files into the database. Safe to run after every pipeline run.

    DATABASE_URL=postgresql://user:password@host/dbname python db/load.py

What it does:
  - creates or updates the schema (db/schema.sql);
  - publications from data/inbox.json dated from the scope start, with their stored official text;
  - verdicts from data/assessments.json: a verdict that differs from the one in force is ADDED and the
    earlier one retired, so the log keeps its history;
  - entries from data/digest.json with their three languages and links. Text and review fields a
    person has changed in the database are left alone (entries reviewed as 'edited');
  - groups of rulings, editorial sources and articles, and the cost of the last run.
Nothing about subscribers or organisations is touched here.
"""
import datetime as dt, email.utils, json, os, pathlib, re, sys

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SCOPE_START = "2026-01-01"

TOPICS = [("soil", "Soil", "Bodem", "Sol"),
          ("environmental-law", "Environmental law", "Omgevingsrecht", "Droit de l'environnement"),
          ("environmental-safety", "Environmental safety", "Omgevingsveiligheid", "Sécurité environnementale"),
          ("permitting", "Environment and permitting", "Omgeving en vergunningen", "Environnement et permis"),
          ("energy-climate", "Energy and climate", "Energie en klimaat", "Énergie et climat"),
          ("circular-products", "Circular economy and products", "Circulaire economie en producten", "Économie circulaire et produits")]
SOURCES = [("eurlex", "EUR-Lex", "EU", "https://eur-lex.europa.eu"),
           ("council", "Council of the EU", "EU", "https://www.consilium.europa.eu"),
           ("staatsblad", "Belgisch Staatsblad", None, "https://www.ejustice.just.fgov.be"),
           ("gwh", "Constitutional Court", "BE", "https://www.const-court.be"),
           ("rvs", "Council of State", "BE", "https://www.raadvanstate.be"),
           ("cass", "Court of Cassation", "BE", "https://www.cass.be"),
           ("codex", "Vlaamse Codex", "VL", "https://codex.vlaanderen.be"),
           ("rvvb", "Raad voor Vergunningsbetwistingen", "VL", "https://www.dbrc.be"),
           ("wallex", "Wallex", "WAL", "https://wallex.wallonie.be")]
OFFICIAL = re.compile(r"europa\.eu|fgov\.be|const-court\.be|raadvst-consetat\.be|raadvanstate\.be|cass\.be|courdecassation\.be|"
                      r"vlaanderen\.be|dbrc\.be|wallonie\.be|brussels|openjustice\.be|belgium\.be", re.I)


def load(name, default):
    p = DATA / name
    return json.loads(p.read_text("utf-8")) if p.exists() else default


def text_of(pid):
    p = DATA / "text" / (re.sub(r"[^A-Za-z0-9]+", "_", pid) + ".txt")
    return p.read_text("utf-8") if p.exists() else None


def day(s):
    """A date from 'YYYY-MM-DD' or an RFC 2822 date; None when it is neither."""
    if not s:
        return None
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        try:
            return email.utils.parsedate_to_datetime(s).date()
        except (TypeError, ValueError):
            return None


def main(url=None):
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set")
    inbox = load("inbox.json", [])
    inbox = inbox if isinstance(inbox, list) else inbox.get("items", [])
    inbox = [i for i in inbox if i["d"] >= SCOPE_START]
    log = load("assessments.json", {"items": {}})
    digest = load("digest.json", {"items": []})["items"]
    groups = load("ruling-groups.json", {"groups": []})
    out = {}
    with psycopg.connect(url) as con, con.cursor() as cur:
        cur.execute((ROOT / "db" / "schema.sql").read_text("utf-8"))
        cur.executemany("insert into topic values (%s,%s,%s,%s,%s) on conflict (code) do update set name_en=excluded.name_en, "
                        "name_nl=excluded.name_nl, name_fr=excluded.name_fr, position=excluded.position",
                        [t + (n,) for n, t in enumerate(TOPICS)])
        cur.executemany("insert into source (code,name,level,url) values (%s,%s,%s,%s) on conflict (code) do update set "
                        "name=excluded.name, level=excluded.level, url=excluded.url", SOURCES)

        # ---- publications
        known = {s[0] for s in SOURCES}
        rows = []
        for i in inbox:
            if i["src"] not in known:
                continue
            t = i.get("title", {})
            extra = {k: i[k] for k in ("kind", "lab", "rule", "k") if i.get(k)}
            rows.append((i["id"], i["src"], i.get("level") or "BE", i.get("t") or "law", i["d"], t.get("nl"), t.get("fr"), t.get("en"),
                         i.get("url") or "", i.get("ref"), i.get("auth"), text_of(i["id"]), json.dumps(extra, ensure_ascii=False)))
        cur.executemany(
            "insert into publication (id,source_code,level,kind,published_on,title_nl,title_fr,title_en,url,reference,authority,official_text,extra) "
            "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (id) do update set level=excluded.level, kind=excluded.kind, "
            "published_on=excluded.published_on, title_nl=excluded.title_nl, title_fr=excluded.title_fr, title_en=excluded.title_en, "
            "url=excluded.url, reference=excluded.reference, authority=excluded.authority, "
            "official_text=coalesce(excluded.official_text, publication.official_text), extra=excluded.extra", rows)
        out["publications"] = len(rows)
        pubs = {r[0] for r in rows}

        # ---- verdicts: add only what differs from the verdict in force
        cur.execute("select publication_id, verdict, test_version, ruling_version, reason, coalesce(second_look,'') from assessment where is_current")
        current = {r[0]: r[1:] for r in cur.fetchall()}
        new = []
        for pid, a in log.get("items", {}).items():
            if pid not in pubs or "verdict" not in a:
                continue
            sig = (a["verdict"], a.get("v", 0), a.get("rv"), a.get("reason", ""), a.get("second_look", "") or "")
            if current.get(pid) == sig:
                continue
            by = a.get("by", "")
            basis = "rule" if by == "rule" else ("full text" if a.get("basis") == "full text" else "title")
            new.append((pid, a["verdict"], by, basis, a.get("v", 0), a.get("rv"), a.get("topics", []), a.get("reason", ""),
                        a.get("confidence"), a.get("ground") or None, a.get("provision") or None, a.get("second_look") or None,
                        day(a.get("at")) or dt.date.today()))
        if new:
            cur.execute("update assessment set is_current = false where is_current and publication_id = any(%s)", ([n[0] for n in new],))
            cur.executemany("insert into assessment (publication_id,verdict,decided_by,basis,test_version,ruling_version,topics,reason,"
                            "confidence,ground,provision,second_look,assessed_on) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", new)
        out["verdicts_added"] = len(new)

        # ---- entries (those a person has edited keep their text)
        cur.execute("select id from entry where review_status = 'edited'")
        edited = {r[0] for r in cur.fetchall()}
        n = 0
        for e in digest:
            pid = next((x for x in e.get("inbox", []) if x in pubs), None)
            if not pid or not e.get("h"):
                continue                      # hand-built items of before the pipeline, and entries outside the scope
            d = e.get("dates") or {}
            cur.execute(
                "insert into entry (id,publication_id,entry_date,levels,kind,status,topics,scope,adopted_on,published_on,in_force_on,written_by,written_on) "
                "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (id) do update set publication_id=excluded.publication_id, "
                "entry_date=excluded.entry_date, levels=excluded.levels, kind=excluded.kind, status=excluded.status, topics=excluded.topics, "
                "scope=excluded.scope, adopted_on=excluded.adopted_on, published_on=excluded.published_on, in_force_on=excluded.in_force_on, "
                "written_by=excluded.written_by, written_on=excluded.written_on, updated_at=now() "
                "where entry.review_status <> 'edited'",
                (e["id"], pid, e["d"], e.get("j", []), e.get("t", "law"), e.get("s", ""), e.get("k", []), e.get("scope"),
                 day(d.get("adopted")), day(d.get("published")), day(d.get("in_force")), e.get("by"), day(e.get("written"))))
            if e["id"] in edited:
                continue
            for lang, (h, a, b) in (("en", (e["h"], e.get("a", ""), e.get("b", ""))), ("nl", (e.get("nl") or [None] * 3)[:3]), ("fr", (e.get("fr") or [None] * 3)[:3])):
                if h:
                    cur.execute("insert into entry_text values (%s,%s,%s,%s,%s) on conflict (entry_id,lang) do update set "
                                "headline=excluded.headline, summary=excluded.summary, body=excluded.body", (e["id"], lang, h, a or "", b or ""))
            cur.execute("delete from entry_link where entry_id = %s", (e["id"],))
            cur.executemany("insert into entry_link values (%s,%s,%s,%s,%s)",
                            [(e["id"], k, u[0], u[1], bool(OFFICIAL.search(u[1]))) for k, u in enumerate(e.get("u", [])) if len(u) >= 2])
            n += 1
        out["entries"] = n

        # ---- groups of rulings: rebuilt from the file
        cur.execute("delete from ruling_group")
        g = 0
        for gr in groups.get("groups", []):
            members = [m for m in gr.get("members", []) if m["id"] in pubs]
            if len(members) < 2:
                continue
            cur.execute("insert into ruling_group (point) values (%s) returning id", (gr.get("point", ""),))
            gid = cur.fetchone()[0]
            cur.executemany("insert into ruling_group_member values (%s,%s,%s) on conflict do nothing",
                            [(gid, m["id"], k == 0) for k, m in enumerate(members)])
            g += 1
        out["ruling_groups"] = g

        # ---- editorial context
        ed = load("editorial.json", {})
        names = {}
        for s in load("sources.json", {}).get("sources", []):
            st = ed.get("sources", {}).get(s["url"], {})
            names[s["name"]] = s["url"]
            cur.execute("insert into editorial_source values (%s,%s,%s,%s,%s,%s) on conflict (url) do update set name=excluded.name, "
                        "last_checked=excluded.last_checked, reachable=excluded.reachable",
                        (s["url"], s["name"], s.get("by"), day(s.get("added")), day(st.get("checked")), st.get("ok")))
        arts = [(a["url"], names[a["source"]], a["title"], day(a.get("date")) or day(a.get("seen")), a.get("k", []))
                for a in ed.get("articles", []) if a.get("source") in names and a.get("url")]
        cur.executemany("insert into editorial_article values (%s,%s,%s,%s,%s) on conflict (url) do update set title=excluded.title, topics=excluded.topics", arts)
        out["editorial_articles"] = len(arts)

        # ---- cost of the last run, per step
        ran = load("status.json", {}).get("ran")
        if ran:
            for step, rep, items in (("assess", log.get("summary", {}), log.get("summary", {}).get("this_run")),
                                     ("write", log.get("writer", {}), log.get("writer", {}).get("this_run")),
                                     ("group", groups, None)):
                api = rep.get("api") or {}
                cur.execute("insert into pipeline_run (ran_at,step,items,api_calls,input_tokens,output_tokens,usd) values (%s,%s,%s,%s,%s,%s,%s) "
                            "on conflict (ran_at,step) do nothing",
                            (ran, step, items, api.get("calls"), api.get("input_tokens"), api.get("output_tokens"), api.get("usd")))
        con.commit()
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main()
