"""Groups court rulings that decide the same point of law, so the site shows the point once.

Input: the rulings assessed as relevant (data/assessments.json), each with the provision and the
one-line reason recorded by the assessment. One call to the model sorts them into groups; a ruling
that stands alone is in no group. Output: data/ruling-groups.json. The step runs again only when
the set of relevant rulings has changed.

In each group the lead is the ruling the site shows: the Council of State before the tribunal, then
the earliest date. The others are listed under it (the site falls back to the first member that has an entry).
    python pipeline/group_rulings.py        (needs ANTHROPIC_API_KEY)
"""
import datetime as dt, hashlib, json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import assess, llm

DATA = assess.DATA
VERSION = 1
SYSTEM = """You are given numbered court rulings in Belgian environmental and planning law, each with the provision it turns on and a one-line note of what it decides. Put together the rulings that decide THE SAME point of law: the same provision read in the same way, typically one leading ruling and later rulings that apply it to other files.

Rules:
- Same provision is not enough: the point decided must be the same.
- When in doubt, do not group.
- A ruling belongs to at most one group. Rulings that stand alone are left out of the answer.

Answer with a JSON array only: [{"point": "<the shared point of law in at most 20 words>", "n": [numbers of the rulings]}]"""


def ref(item):
    n = item["id"].split(":", 1)[1]
    return ("Raad van State / Conseil d'État, nr. %s" % n) if item["src"] == "rvs" else n


def rank(item):
    return (0 if item["src"] == "rvs" else 1, item["d"], item["id"])


def group(items, log, client, today):
    rel = sorted((i for i in items if assess.is_ruling(i) and i["d"] >= assess.SCOPE_START
                  and log["items"].get(i["id"], {}).get("verdict") == "relevant" and assess.ruling_current(log["items"][i["id"]])),
                 key=lambda i: i["id"])
    key = hashlib.sha1(("%d|" % VERSION + "|".join(i["id"] for i in rel)).encode()).hexdigest()
    old = assess.load("ruling-groups.json", {})
    if old.get("key") == key:
        return old, False
    if len(rel) < 2:
        return {"key": key, "version": VERSION, "groups": [], "updated": today}, True
    if not client.available():
        return old, False
    lines = ["%d. [%s] %s | %s" % (n + 1, i["d"], log["items"][i["id"]].get("provision", "")[:200], log["items"][i["id"]].get("reason", "")[:200])
             for n, i in enumerate(rel)]
    reply = client.ask(llm.MODELS["writer"], SYSTEM, "\n".join(lines), max_tokens=6000)
    seen, groups = set(), []
    for g in llm.json_block(reply):
        ns = [int(x) for x in g.get("n", []) if str(x).isdigit() and 1 <= int(x) <= len(rel) and int(x) not in seen]
        if len(ns) < 2:
            continue
        seen.update(ns)
        members = sorted((rel[x - 1] for x in ns), key=rank)
        groups.append({"point": str(g.get("point", ""))[:200], "lead": members[0]["id"],
                       "members": [{"id": m["id"], "d": m["d"], "url": m.get("url", ""), "ref": ref(m)} for m in members]})
    return {"key": key, "version": VERSION, "groups": groups, "rulings": len(rel), "updated": today,
            "by": llm.MODELS["writer"], "api": client.report()}, True


def main():
    inbox = assess.load("inbox.json", [])
    inbox = inbox if isinstance(inbox, list) else inbox.get("items", [])
    log = assess.load("assessments.json", {"items": {}})
    client = llm.Client(cap_usd=0.25)
    out, changed = group(inbox, log, client, dt.date.today().isoformat())
    if changed:
        (DATA / "ruling-groups.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), "utf-8")
    print(json.dumps({"changed": changed, "groups": len(out.get("groups", [])),
                      "grouped": sum(len(g["members"]) for g in out.get("groups", []))}))


if __name__ == "__main__":
    main()
