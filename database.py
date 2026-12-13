"""Turns cached source records into the Scrollodex schema, reports gaps and exports browser files."""
import json, re, sqlite3, datetime
from pathlib import Path
from wikidata import AWARD_PROPS, INVERSE_PROPS, CREDITS, TERMS, claims, value, ids, qualifiers

def label(entity, field="labels"):
    data = (entity or {}).get(field, {})
    return (data.get("en") or data.get("mul") or {}).get("value")

def date(entity, *props):
    """Earliest date from the first property that has one, at the source's precision."""
    for prop in props:
        found = []
        for c in claims(entity or {}, prop):
            v = value(c)
            if v.get("precision", 0) >= 9 and v["time"].startswith("+"):
                found.append(v["time"][1:{9: 5, 10: 8}.get(v["precision"], 11)])
        if found:
            return min(found)
    return None

ORGANISATIONS = [(r"academy award", "Academy Awards"), (r"bafta|british academy", "BAFTA"), (r"golden globe", "Golden Globes"),
                 (r"primetime emmy", "Primetime Emmy Awards"), (r"emmy", "Other Emmy Awards"), (r"screen actors guild", "SAG Awards"),
                 (r"c[ée]sar", "César Awards"), (r"goya", "Goya Awards"), (r"annie award", "Annie Awards")]

class Builder:
    def __init__(self, path, cache):
        self.cache = cache
        self.db = sqlite3.connect(path)
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.db.execute("INSERT OR IGNORE INTO sources(name,url,licence,licence_url) VALUES('Wikidata','https://www.wikidata.org',"
                        "'CC0 1.0','https://creativecommons.org/publicdomain/zero/1.0/')")
        self.memo = {}
        self.source = self.db.execute("SELECT id FROM sources WHERE name='Wikidata'").fetchone()[0]

    def upsert(self, table, entity, qid, fields):
        """Insert or update by external ID, so re-importing never duplicates."""
        if (entity, qid) in self.memo:
            return self.memo[entity, qid]
        record = self.cache.get(qid) or {}
        for external in (qid, record.get("redirects", {}).get("to", record.get("id", qid))):
            row = self.db.execute("SELECT entity_id FROM external_ids WHERE entity=? AND source_id=? AND external_id=?",
                                  (entity, self.source, external)).fetchone()
            if row:
                break
        if row:
            key = row[0]
            self.db.execute(f"UPDATE {table} SET {','.join(f + '=?' for f in fields)} WHERE id=?", (*fields.values(), key))
        else:
            key = self.db.execute(f"INSERT INTO {table}({','.join(fields)}) VALUES({','.join('?' * len(fields))})",
                                  tuple(fields.values())).lastrowid
        for external in {qid, record.get("id", qid)}:  # merged items keep both IDs
            self.db.execute("INSERT OR IGNORE INTO external_ids VALUES(?,?,?,?)", (entity, self.source, external, key))
        self.memo[entity, qid] = key
        return key

    def person(self, qid):
        e = self.cache.get(qid)
        if not label(e):
            return None
        return self.upsert("people", "person", qid, {"name": label(e), "description": label(e, "descriptions")})

    def category(self, qid):
        e = self.cache.get(qid)
        name = label(e) or qid
        organisation, basis = next(((o, "category name") for p, o in ORGANISATIONS if re.search(p, name, re.I)), (None, None))
        if not organisation:
            for giver in ids(e or {}, "P1027"):
                if label(self.cache.get(giver)):
                    organisation, basis = label(self.cache.get(giver)), "conferred by"
                    break
        return self.upsert("award_categories", "category", qid, {"name": name, "organisation": organisation, "organisation_basis": basis})

    def ceremony(self, qid):
        e = self.cache.get(qid)
        year = date(e, "P585", "P580")
        return self.upsert("ceremonies", "ceremony", qid, {"name": label(e) or qid, "year": year and int(year[:4])})

    def build(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        titles, raw, people = {}, [], set()
        self.memo = {}
        with self.db:  # one transaction: a failed build leaves the database unchanged
            for qid, kind in self.cache.titles():
                e = self.cache.get(qid)
                originals = [value(c) for c in claims(e or {}, "P1476")]
                name = label(e) or (originals[0]["text"] if originals else None)
                classes = [label(self.cache.get(x)) or "" for x in ids(e or {}, "P31")]
                if not name or any(re.search(r"\b(episode|season)\b", c, re.I) for c in classes):
                    continue
                released = date(e, *(("P580", "P577") if kind == "tv" else ("P577", "P580")))
                markers = [label(self.cache.get(x)) or "" for x in ids(e, "P31") + ids(e, "P136")]
                title = self.upsert("titles", "title", qid, {
                    "type": kind, "title": name,
                    "original_title": originals[0]["text"] if originals else None,
                    "original_title_language": originals[0]["language"] if originals else None,
                    "year": released and int(released[:4]), "release_date": released,
                    "is_animation": 1 if any(re.search("animat|anime", m, re.I) for m in markers) else None,
                    "description": label(e, "descriptions"), "source_id": self.source,
                    "source_revision": e.get("lastrevid"), "updated_at": now})
                titles[qid] = title
                for table in ("title_terms", "credits"):
                    self.db.execute(f"DELETE FROM {table} WHERE title_id=? AND source_id=?", (title, self.source))
                for prop, term_kind in TERMS.items():
                    for term in ids(e, prop):
                        text = label(self.cache.get(term))
                        if text:
                            key = self.upsert("terms", term_kind, term, {"kind": term_kind, "name": text})
                            self.db.execute("INSERT OR IGNORE INTO title_terms VALUES(?,?,?)", (title, key, self.source))
                for prop, role in CREDITS.items():
                    for qperson in ids(e, prop):
                        person = self.person(qperson)
                        if person:
                            people.add(qperson)
                            self.db.execute("INSERT OR IGNORE INTO credits VALUES(?,?,?,?)", (title, person, role, self.source))
            raw = self.collect_awards(titles, people)
            self.db.execute("DELETE FROM awards WHERE source_id=?", (self.source,))
            self.write_awards(raw, titles)

    def collect_awards(self, titles, people):
        """Gather awards from works, people, and category/ceremony records."""
        found = []  # (category, status, year, ceremony, work, person, reference)
        def add(claim, category, status, work, person, ref):
            ceremony = next((v["id"] for v in qualifiers(claim, "P805")), None)
            when = next((v["time"][1:5] for v in qualifiers(claim, "P585") if v.get("precision", 0) >= 9), None)
            when = when or date(self.cache.get(ceremony), "P585", "P580")
            found.append((category, status, int(when[:4]) if when else None, ceremony, work, person, ref))
        categories = set()
        for qid in [*titles, *people]:
            e = self.cache.get(qid)
            for prop, status in AWARD_PROPS.items():
                for c in claims(e, prop):
                    category = value(c)["id"]
                    categories.add(category)
                    categories.update(v["id"] for v in qualifiers(c, "P805"))
                    if qid in titles:
                        recipients = [v["id"] for q in ("P1346", "P2453") for v in qualifiers(c, q)] or [None]
                        for who in recipients:
                            add(c, category, status, qid, who, f"{qid} {prop}")
                    else:
                        for work in [v["id"] for v in qualifiers(c, "P1686")] or [None]:
                            add(c, category, status, work, qid, f"{qid} {prop}")
        for holder in categories:
            e = self.cache.get(holder) or {}
            for prop, status in INVERSE_PROPS.items():
                for c in claims(e, prop):
                    target = value(c)["id"]
                    works = [v["id"] for v in qualifiers(c, "P1686")]
                    work = target if target in titles else next((w for w in works if w in titles), None)
                    who = None if target in titles else target
                    # A dated record is a ceremony, not a category, so its winners have no known category: skip.
                    if (work or who in people) and not date(e, "P585"):
                        add(c, holder, status, work, who, f"{holder} {prop}")
        return found

    def write_awards(self, raw, titles):
        # Wins first, then the most detailed version of each record.
        raw.sort(key=lambda a: (a[1] != "won", a[2] is None, a[5] is None, a[4] is None, a[6]))
        kept, seen = [], {}
        for category, status, year, ceremony, work, person, ref in raw:
            if work not in titles:
                work = None
            qperson = person if person and label(self.cache.get(person)) else None
            if not work and not qperson:
                continue
            key = (category, "work", work) if work else (category, "person", qperson)
            duplicate = any((year is None or k[2] == year) and (qperson is None or k[5] == qperson) for k in seen.get(key, []))
            if not duplicate:
                record = (category, status, year, ceremony, work, qperson, ref)
                kept.append(record)
                seen.setdefault(key, []).append(record)
                if work and qperson:  # so a person-only copy of this award is recognised too
                    seen.setdefault((category, "person", qperson), []).append(record)
        for category, status, year, ceremony, work, person, ref in kept:
            self.db.execute("INSERT INTO awards(category_id,status,year,ceremony_id,title_id,person_id,source_id,source_reference)"
                            " VALUES(?,?,?,?,?,?,?,?)", (self.category(category), status, year,
                            self.ceremony(ceremony) if ceremony else None, titles.get(work),
                            self.person(person) if person else None, self.source, ref))

def report(db):
    one = lambda q: db.execute(q).fetchone()[0]
    total = one("SELECT COUNT(*) FROM titles")
    result = {"titles": total, "films": one("SELECT COUNT(*) FROM titles WHERE type='film'"),
              "tv_series": one("SELECT COUNT(*) FROM titles WHERE type='tv'"), "people": one("SELECT COUNT(*) FROM people"),
              "award_records": one("SELECT COUNT(*) FROM awards"), "wins": one("SELECT COUNT(*) FROM awards WHERE status='won'"),
              "known_animation": one("SELECT COUNT(*) FROM titles WHERE is_animation=1"),
              "same_name_type_year_to_review": one("SELECT COUNT(*) FROM (SELECT 1 FROM titles GROUP BY lower(title),type,year HAVING COUNT(*)>1)")}
    columns = [r[1] for r in db.execute("PRAGMA table_info(title_completeness)")][1:]
    result["percent_missing"] = {c[3:]: round(100 * one(f"SELECT COALESCE(SUM({c}),0) FROM title_completeness") / total, 1)
                                 for c in columns} if total else {}
    return result

def export(db, folder, shards=256):
    """Static JSON for the browser: small search files by first letter, details in numbered shards."""
    folder = Path(folder)
    for name in ("search", "titles"):
        (folder / name).mkdir(parents=True, exist_ok=True)
        for old in (folder / name).glob("*.json"):
            old.unlink()
    index, details = {}, {}
    for key, kind, title, original, year in db.execute("SELECT id,type,title,original_title,year FROM titles"):
        for letter in {(name[:1].lower() if name[:1].isascii() and name[:1].isalnum() else "_") for name in (title, original) if name}:
            index.setdefault(letter, []).append([key, title, original, year, kind])
        detail = {"id": key, "type": kind, "title": title, "originalTitle": original, "year": year}
        detail["terms"] = db.execute("SELECT m.kind,m.name FROM title_terms x JOIN terms m ON m.id=x.term_id WHERE title_id=?", (key,)).fetchall()
        detail["credits"] = db.execute("SELECT c.role,p.id,p.name FROM credits c JOIN people p ON p.id=c.person_id WHERE title_id=?", (key,)).fetchall()
        detail["awards"] = db.execute("SELECT a.status,c.organisation,c.name,a.year,p.name FROM awards a JOIN award_categories c ON c.id=a.category_id"
                                      " LEFT JOIN people p ON p.id=a.person_id WHERE a.title_id=?", (key,)).fetchall()
        detail["description"], detail["animation"] = db.execute("SELECT description,is_animation FROM titles WHERE id=?", (key,)).fetchone()
        details.setdefault(key % shards, {})[key] = detail
    for name, data in (("search", index), ("titles", details)):
        for part, content in data.items():
            (folder / name / f"{part}.json").write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"shards": shards, "source": "Wikidata (CC0 1.0)", **report(db)}), encoding="utf-8")
