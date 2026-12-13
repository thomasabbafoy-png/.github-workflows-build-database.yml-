"""Offline tests with INVENTED records. They check the logic, not real Wikidata coverage."""
import json, tempfile, unittest
from pathlib import Path
import wikidata, database

def snak(v): return {"datavalue": {"value": v}}
def st(v, **quals): return {"mainsnak": snak(v), "qualifiers": {p: [snak(x)] for p, x in quals.items()}}
def item(q, **quals): return st({"id": q}, **quals)
def when(y): return {"time": f"+{y}-00-00T00:00:00Z", "precision": 9}
def ent(q, name, **claims): return {"id": q, "labels": {"en": {"value": name}}, "claims": claims}

RECORDS = [
    ent("Q10", "Same Name", P31=[item("Q11424")], P577=[st(when(1990))], P161=[item("Q1")], P1411=[item("Q20", P585=when(1991))]),
    ent("Q11", "Same Name", P31=[item("Q5398426")], P580=[st(when(2020))], P136=[item("Q30")]),
    ent("Q1", "Test Actor", P166=[item("Q20", P585=when(1991), P1686={"id": "Q10"})]),
    ent("Q20", "Academy Award for Testing", P2453=[item("Q11", P585=when(2021))]),
    ent("Q30", "animated series"), ent("Q11424", "film"), ent("Q5398426", "television series"),
]

class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cache = wikidata.Cache(self.dir / "cache.sqlite")
        for r in RECORDS:
            self.cache.put(r["id"], r)
        self.cache.db.executemany("INSERT INTO discovered VALUES(?,?)", [("Q10", "film"), ("Q11", "tv")])
        self.builder = database.Builder(self.dir / "db.sqlite", self.cache)
        self.builder.build()
        self.q = lambda s: self.builder.db.execute(s).fetchall()

    def tearDown(self):
        self.builder.db.close(); self.cache.db.close(); self.tmp.cleanup()

    def test_remake_and_series_stay_separate(self):
        self.assertEqual(self.q("SELECT type,year FROM titles ORDER BY year"), [("film", 1990), ("tv", 2020)])

    def test_awards_from_three_places_without_duplicates(self):
        rows = self.q("SELECT status,year,title_id IS NOT NULL,person_id IS NOT NULL FROM awards ORDER BY year")
        # The person's win supersedes the film's nomination; the category record supplies the series nomination.
        self.assertEqual(rows, [("won", 1991, 1, 1), ("nominated", 2021, 1, 0)])

    def test_unknown_is_null(self):
        self.assertEqual(self.q("SELECT is_animation FROM titles ORDER BY year"), [(None,), (1,)])

    def test_rebuild_updates_in_place(self):
        before = self.q("SELECT id,title FROM titles ORDER BY id")
        self.cache.put("Q10", dict(RECORDS[0], labels={"en": {"value": "Renamed"}}))
        self.builder.build()
        after = self.q("SELECT id,title FROM titles ORDER BY id")
        self.assertEqual([r[0] for r in before], [r[0] for r in after])
        self.assertIn("Renamed", [r[1] for r in after])
        self.assertEqual(self.q("SELECT COUNT(*) FROM awards"), [(2,)])

    def test_report_and_export(self):
        self.assertEqual(database.report(self.builder.db)["titles"], 2)
        database.export(self.builder.db, self.dir / "out")
        self.assertEqual(len(json.loads((self.dir / "out/search/s.json").read_text())), 2)

    def test_fetch_retries_truncated_replies(self):
        original = wikidata.api_entities
        wikidata.api_entities = lambda batch: {batch[0]: ent(batch[0], "x")}  # only one per reply
        try:
            self.assertTrue(self.cache.fetch(["Q900", "Q901", "Q902"]))
        finally:
            wikidata.api_entities = original
        self.assertIsNotNone(self.cache.get("Q902"))

    def test_busy_server_is_waited_out(self):
        original, sleep, replies = wikidata.api_entities, wikidata.time.sleep, [wikidata.Busy(5)] * 20
        def reply(batch):
            if replies:
                raise replies.pop()
            return {q: ent(q, "x") for q in batch}
        wikidata.api_entities, wikidata.time.sleep = reply, lambda s: None
        try:
            self.assertTrue(self.cache.fetch(["Q950"]))
        finally:
            wikidata.api_entities, wikidata.time.sleep = original, sleep
        self.assertIsNotNone(self.cache.get("Q950"))

if __name__ == "__main__":
    unittest.main()
