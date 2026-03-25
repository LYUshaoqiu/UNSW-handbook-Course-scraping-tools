# handbook-scraper

A scraper and backend data project for the UNSW Handbook.

This repo is currently pinned to the `2025` handbook. It does not implicitly
roll over to `2026`.

## What This Repo Contains

- legacy pipeline commands for course / program / specialisation scraping
- a `2025` handbook export script that writes directly to `CSV` and `SQLite`
- processed handbook JSON used by the backend

## 2025 Course Export

To export all `2025` handbook course pages into `CSV` and `SQLite`:

```bash
python scripts/export_unsw_2025_courses.py --timeout 20 --sleep 0.1 --log-every 10
```

This exporter:

- scrapes all `2025` course pages listed in the public UNSW sitemap
- writes records incrementally instead of waiting until the very end
- exports all study levels found under `.../courses/2025/...`
- produces files you can inspect even if the run is interrupted

Generated output files:

- `data/final_data/exports/unsw_handbook_courses_2025.csv`
- `data/final_data/exports/unsw_handbook_courses_2025.sqlite`
- `data/final_data/exports/unsw_handbook_courses_2025_progress.json`
- `data/final_data/exports/unsw_handbook_courses_2025_progress.log`
- `data/final_data/exports/unsw_handbook_courses_2025_failures.json`

## Progress Monitoring

Check current progress:

```bash
Get-Content .\data\final_data\exports\unsw_handbook_courses_2025_progress.json
```

Tail the progress log:

```bash
Get-Content .\data\final_data\exports\unsw_handbook_courses_2025_progress.log -Wait
```

## Viewing The SQLite Output

Quick count:

```bash
python -c "import sqlite3; c=sqlite3.connect(r'data/final_data/exports/unsw_handbook_courses_2025.sqlite'); print(c.execute('select count(*) from courses').fetchone()[0]); c.close()"
```

Inspect a few rows in PowerShell:

```powershell
@'
import sqlite3

conn = sqlite3.connect(r"data/final_data/exports/unsw_handbook_courses_2025.sqlite")
cur = conn.cursor()

print(cur.execute("SELECT COUNT(*) FROM courses").fetchone())

for row in cur.execute("SELECT code, title, study_level FROM courses LIMIT 10"):
    print(row)

conn.close()
'@ | python -
```

## Legacy Pipeline Commands

The original pipeline is still available:

```bash
python -m runprocessors --type course --stage scrape --year 2025
python -m runprocessors --type program --stage scrape --year 2025
python -m runprocessors --type specialisation --stage scrape --year 2025
```

## Uploading To Your Own Git Repository

If you want to push this project to your own remote:

```bash
git remote remove origin
git remote add origin <your-git-url>
git add .
git commit -m "Add UNSW 2025 handbook scraper and usage docs"
git push -u origin main
```

If your default branch is not `main`, replace it with your branch name.
