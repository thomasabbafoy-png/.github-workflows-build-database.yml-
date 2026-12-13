# Scrollodex database v0.2

Resumable Wikidata → SQLite importer. Respects Wikimedia limits.

## How to continue a previous run (no Re-run button needed)

1. Go to the **Actions** tab of the repository.
2. In the left sidebar click **Build database**.
3. Click the **Run workflow** button (top right).
4. Keep the same **limit** you used last time (e.g. 200).
5. Click the green **Run workflow** button.

The new run automatically restores the previous cache and continues from where it left off.  
You will get a `scrollodex-report` artifact every time (even if it stops early).

## First-time setup
- Push these files to a **public** repository (Actions are free on public repos).
- The workflow file must be at `.github/workflows/build-database.yml`.

## Local
```bash
python3 -m unittest -v
python3 pipeline.py all --limit 200
```
