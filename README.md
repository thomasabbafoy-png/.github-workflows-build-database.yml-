Scrollodex database v0.1
Status: tested offline with invented records only. It has NOT yet run against real Wikidata.
Architecture
Wikidata -> wikidata.py (raw cache) -> database.py (our schema, scrollodex.sqlite) -> static JSON -> app. The app is not connected yet. Only wikidata.py and the mapping in database.py know about Wikidata.
Run from a phone, free (GitHub Actions)
Create a public GitHub repository. Standard runners are free for public repositories.
Upload all the .py files, schema.sql and this README to its top level.
Add file > Create new file, name it .github/workflows/build-database.yml, paste that file's contents.
Actions > Build database > Run workflow. Keep 200 for the first run. To count what is available first, run with limit 0 and stage discover; the log shows films and TV series.
Download the scrollodex-database artifact and send back report.json.
A full run (limit 0) stops itself before the 6-hour job limit. Run it again to continue. The cache is kept by GitHub for a limited time and size, so do not leave a half-finished run for weeks.
Run on a computer
python3 -m unittest then python3 pipeline.py all --limit 200. No installs needed.
Updating
python3 pipeline.py all --refresh-days 30 finds new titles and re-downloads old records. Our IDs do not change. Records deleted at source are not removed automatically.
Known limits
Titles are found by their "instance of" class. A sample uses only the two main classes and is not representative.
Awards are read from works, people and award categories. Ceremony-page winner lists and Wikipedia text are not read.
An award organisation is inferred from the category name or "conferred by", and may be blank.
Animation is 1 when recorded and blank (unknown) otherwise.
No award record never means a title has no award.
Same name, type and year are reported for review, not merged.
Personal awards are only linked to a title when the source says which work they were for.
Licensing
Data: Wikidata structured data, CC0 1.0, recorded per row. No Wikipedia text, images, ratings, IMDb or TMDB data.
