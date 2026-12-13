-- Scrollodex master database, schema v1. NULL always means "unknown", never "no".
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, url TEXT, licence TEXT, licence_url TEXT);
CREATE TABLE IF NOT EXISTS titles(
  id INTEGER PRIMARY KEY,               -- our own ID, stable across updates and providers
  type TEXT NOT NULL CHECK(type IN ('film','tv')),
  title TEXT NOT NULL, original_title TEXT, original_title_language TEXT,
  year INTEGER, release_date TEXT,      -- YYYY, YYYY-MM or YYYY-MM-DD: only as precise as the source
  is_animation INTEGER CHECK(is_animation IN (0,1)),
  description TEXT, source_id INTEGER NOT NULL REFERENCES sources(id), source_revision INTEGER, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT);
CREATE TABLE IF NOT EXISTS terms(id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('genre','language','country')), name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS award_categories(id INTEGER PRIMARY KEY, name TEXT NOT NULL, organisation TEXT, organisation_basis TEXT);
CREATE TABLE IF NOT EXISTS ceremonies(id INTEGER PRIMARY KEY, name TEXT NOT NULL, year INTEGER);
-- Maps any provider's identifier to our ID. A new provider adds rows here, not columns.
CREATE TABLE IF NOT EXISTS external_ids(
  entity TEXT NOT NULL, source_id INTEGER NOT NULL REFERENCES sources(id), external_id TEXT NOT NULL, entity_id INTEGER NOT NULL,
  PRIMARY KEY(entity, source_id, external_id));
CREATE TABLE IF NOT EXISTS title_terms(title_id INTEGER NOT NULL REFERENCES titles(id), term_id INTEGER NOT NULL REFERENCES terms(id),
  source_id INTEGER NOT NULL, PRIMARY KEY(title_id, term_id));
CREATE TABLE IF NOT EXISTS credits(title_id INTEGER NOT NULL REFERENCES titles(id), person_id INTEGER NOT NULL REFERENCES people(id),
  role TEXT NOT NULL, source_id INTEGER NOT NULL, PRIMARY KEY(title_id, person_id, role));
CREATE TABLE IF NOT EXISTS awards(
  id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES award_categories(id),
  status TEXT NOT NULL CHECK(status IN ('won','nominated')), year INTEGER, ceremony_id INTEGER REFERENCES ceremonies(id),
  title_id INTEGER REFERENCES titles(id), person_id INTEGER REFERENCES people(id),
  source_id INTEGER NOT NULL, source_reference TEXT NOT NULL,
  CHECK(title_id IS NOT NULL OR person_id IS NOT NULL));
CREATE INDEX IF NOT EXISTS titles_name ON titles(title COLLATE NOCASE, year);
CREATE INDEX IF NOT EXISTS credits_person ON credits(person_id);
CREATE INDEX IF NOT EXISTS awards_title ON awards(title_id);
CREATE INDEX IF NOT EXISTS awards_category ON awards(category_id, year);
CREATE VIEW IF NOT EXISTS title_completeness AS SELECT t.id,
  t.year IS NULL AS no_year, t.description IS NULL AS no_description, t.original_title IS NULL AS no_original_title,
  NOT EXISTS(SELECT 1 FROM title_terms x JOIN terms m ON m.id=x.term_id WHERE x.title_id=t.id AND m.kind='language') AS no_language,
  NOT EXISTS(SELECT 1 FROM title_terms x JOIN terms m ON m.id=x.term_id WHERE x.title_id=t.id AND m.kind='country') AS no_country,
  NOT EXISTS(SELECT 1 FROM title_terms x JOIN terms m ON m.id=x.term_id WHERE x.title_id=t.id AND m.kind='genre') AS no_genre,
  NOT EXISTS(SELECT 1 FROM credits c WHERE c.title_id=t.id AND c.role='cast') AS no_cast,
  NOT EXISTS(SELECT 1 FROM credits c WHERE c.title_id=t.id AND c.role='director') AS no_director,
  NOT EXISTS(SELECT 1 FROM awards a WHERE a.title_id=t.id) AS no_award_record  -- unknown, NOT "never awarded"
  FROM titles t;
