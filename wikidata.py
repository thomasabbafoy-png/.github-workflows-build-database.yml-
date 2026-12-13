"""Wikidata source adapter: the only file that talks to Wikimedia. Keeps a resumable raw cache."""
import csv, io, json, sqlite3, time, urllib.error, urllib.parse, urllib.request, zlib

API = "https://www.wikidata.org/w/api.php"
# Standard SPARQL 1.1 only: v2 (QLever) first, the old service as fallback until it is retired.
SPARQL = ["https://query-next.wikidata.org/sparql", "https://query.wikidata.org/sparql"]
UA = "ScrollodexImporter/0.1 (https://monumental-rugelach-4f443e.netlify.app)"
FILM, TV = "Q11424", "Q5398426"
CREDITS = {"P161": "cast", "P725": "voice", "P57": "director", "P58": "writer", "P170": "creator", "P162": "producer", "P86": "composer"}
TERMS = {"P136": "genre", "P364": "language", "P495": "country"}
AWARD_PROPS = {"P166": "won", "P1411": "nominated"}      # on works and people
INVERSE_PROPS = {"P1346": "won", "P2453": "nominated"}   # on award categories and ceremonies
KEEP = set(CREDITS) | set(TERMS) | set(AWARD_PROPS) | set(INVERSE_PROPS) | {"P31", "P577", "P580", "P1476", "P585", "P1027"}

def claims(entity, prop):
    return [c for c in entity.get("claims", {}).get(prop, [])
            if c.get("rank") != "deprecated" and "datavalue" in c.get("mainsnak", {})]

def value(claim):
    return claim["mainsnak"]["datavalue"]["value"]

def ids(entity, prop):
    return [value(c)["id"] for c in claims(entity, prop)]

def qualifiers(claim, prop):
    return [q["datavalue"]["value"] for q in claim.get("qualifiers", {}).get(prop, []) if "datavalue" in q]

def request(url, params, accept="application/json"):
    data = urllib.parse.urlencode(params).encode()
    for attempt in range(5):
        try:
            time.sleep(1)  # one request at a time, at most one per second
            req = urllib.request.Request(url, data, {"User-Agent": UA, "Accept": accept})
            with urllib.request.urlopen(req, timeout=120) as response:
                return response.read().decode()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt == 4 or getattr(error, "code", 500) in (400, 403, 404):
                raise
            wait = getattr(error, "headers", None) and error.headers.get("Retry-After")
            time.sleep(int(wait) if wait and wait.isdigit() else 10 * 2 ** attempt)

def sparql(query):
    for endpoint in SPARQL:
        try:
            text = request(endpoint, {"query": query}, "text/csv")
            if "TimeoutException" in text:  # a partial result must never pass as complete
                raise TimeoutError("query timed out on " + endpoint)
            return list(csv.DictReader(io.StringIO(text)))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last = error
    raise last

class Busy(Exception):
    """Wikidata asked us to wait (server lag). Not a failure."""
    def __init__(self, seconds):
        super().__init__(seconds)
        self.seconds = min(60, max(5, seconds))

def api_entities(batch):
    body = request(API, {"action": "wbgetentities", "format": "json", "ids": "|".join(batch),
                         "props": "info|labels|descriptions|claims", "languages": "en|mul", "maxlag": 10})
    result = json.loads(body)
    if "error" in result:
        if result["error"].get("code") == "maxlag":
            raise Busy(int(result["error"].get("lag", 10)))
        raise RuntimeError(result["error"].get("info", "Wikidata API error"))
    return result.get("entities", {})

class Cache:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""CREATE TABLE IF NOT EXISTS entities(qid TEXT PRIMARY KEY, body BLOB, fetched REAL);
            CREATE TABLE IF NOT EXISTS discovered(qid TEXT PRIMARY KEY, kind TEXT);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);""")

    def put(self, qid, entity):
        entity = dict(entity, claims={p: v for p, v in entity.get("claims", {}).items() if p in KEEP})
        self.db.execute("INSERT OR REPLACE INTO entities VALUES(?,?,?)",
                        (qid, zlib.compress(json.dumps(entity).encode()), time.time()))

    def get(self, qid):
        row = self.db.execute("SELECT body FROM entities WHERE qid=?", (qid,)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def titles(self):
        return self.db.execute("SELECT qid, kind FROM discovered ORDER BY CAST(substr(qid,2) AS INTEGER)").fetchall()

    def discovered_with(self, limit):
        """True only if discovery finished for this sample size."""
        row = self.db.execute("SELECT value FROM meta WHERE key='limit'").fetchone()
        return bool(row) and row[0] == str(limit)

    def fetch(self, wanted, deadline=None, refresh_days=None):
        """Download entities that are missing (or stale). Returns False if time ran out."""
        cutoff = time.time() - refresh_days * 86400 if refresh_days is not None else 0
        have = {q for q, in self.db.execute("SELECT qid FROM entities WHERE fetched>=?", (cutoff,))}
        todo = sorted(set(wanted) - have)
        size = 40  # slightly smaller default batch to reduce maxlag pressure
        stalls, waited, total, shown = 0, 0, len(todo), time.time()
        start = time.time()
        print(f"Need to download {total} records (already cached: {len(have)})", flush=True)
        while todo:
            if deadline and time.time() > deadline:
                print(f"Time limit reached. Remaining: {len(todo)}", flush=True)
                return False
            batch = todo[-size:]
            try:
                found = api_entities(batch)
            except Busy as busy:
                print(f"Wikidata busy (maxlag); waiting {busy.seconds}s. Remaining: {len(todo)}", flush=True)
                time.sleep(busy.seconds)
                waited += busy.seconds
                if waited > 1800:  # half an hour with no progress: stop cleanly
                    print("Too many consecutive busy responses; stopping cleanly.", flush=True)
                    return False
                # Temporarily shrink batch after busy to be gentler
                size = max(10, size // 2)
                continue
            waited = 0
            now = time.time()
            if now - shown > 30:
                done_so_far = total - len(todo)
                rate = done_so_far / max(1, now - start)
                eta = int(len(todo) / max(0.01, rate)) if rate else 0
                print(f"Progress: {done_so_far}/{total} downloaded, {len(todo)} remaining, ~{rate:.1f}/s, ETA {eta//60}m{eta%60}s", flush=True)
                shown = now
            done = set()
            for key, entity in found.items():
                asked = entity.get("redirects", {}).get("from", key)
                self.put(asked, entity)
                done.add(asked)
            self.db.commit()
            del todo[-len(batch):]
            todo += [q for q in batch if q not in done]
            if done:
                stalls = 0
                size = min(40, size + 5)  # slowly grow back
            else:
                stalls, size = stalls + 1, max(1, size // 2)
                if stalls > 8:
                    print("Skipping item with no data: " + batch[-1], flush=True)
                    self.put(batch[-1], {"id": batch[-1], "missing": ""})
                    if batch[-1] in todo:
                        todo.remove(batch[-1])
                    stalls = 0
        print(f"Fetch complete: {total} records downloaded.", flush=True)
        return True

def discover(cache, limit=0):
    """Find film and TV IDs. Episodes and seasons are excluded by class."""
    cache.db.execute("DELETE FROM meta")
    cache.db.execute("DELETE FROM discovered")
    tail = f" LIMIT {int(limit)}" if limit else ""
    def tree(root):
        rows = sparql(f"PREFIX wd: <http://www.wikidata.org/entity/> PREFIX wdt: <http://www.wikidata.org/prop/direct/> "
                      f"SELECT DISTINCT ?c WHERE {{ ?c wdt:P279* wd:{root} }}")
        return {r["c"].rsplit("/", 1)[1] for r in rows}
    skip = tree("Q21191270") | tree("Q3464665")  # episodes, seasons
    tv = tree(TV) - skip
    film = tree(FILM) - skip - tv
    for kind, root, classes in (("film", FILM, film), ("tv", TV, tv)):
        others = sorted(classes - {root})
        # A sample looks at the main class only; a full run covers every subclass.
        groups = [[root]] + ([] if limit else [others[i:i + 100] for i in range(0, len(others), 100)])
        for group in groups:
            values = " ".join("wd:" + c for c in group)
            rows = sparql("PREFIX wd: <http://www.wikidata.org/entity/> PREFIX wdt: <http://www.wikidata.org/prop/direct/> "
                          f"SELECT ?item WHERE {{ VALUES ?c {{ {values} }} ?item wdt:P31 ?c }}{tail}")
            cache.db.executemany("INSERT OR REPLACE INTO discovered VALUES(?,?)",
                                 [(r["item"].rsplit("/", 1)[1], kind) for r in rows])
            cache.db.commit()
    cache.db.execute("INSERT INTO meta VALUES('limit',?)", (str(limit),))
    cache.db.commit()

def references(entity):
    """IDs a work, person or category points to that we also need."""
    found = set()
    for prop in ("P31", "P1027", *CREDITS, *TERMS, *INVERSE_PROPS):
        found.update(ids(entity, prop))
    for prop in (*AWARD_PROPS, *INVERSE_PROPS):
        for claim in claims(entity, prop):
            found.add(value(claim)["id"])
            for q in ("P805", "P1686", "P1346", "P2453"):
                found.update(v["id"] for v in qualifiers(claim, q))
    return found

def fetch_all(cache, deadline=None, refresh_days=None):
    """Titles, then what they reference, then what the awards reference."""
    wanted = [q for q, _ in cache.titles()]
    seen = set()
    for _ in range(3):
        if not cache.fetch(wanted, deadline, refresh_days):
            return False
        seen.update(wanted)
        following = set()
        for qid in wanted:
            following |= references(cache.get(qid) or {})
        wanted = sorted(following - seen)
    return True
