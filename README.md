**English** | [Español](README.es.md)

# Melodix Analytics — Star Schema Data Warehouse

An end-to-end analytics pipeline for **Melodix**, a fictional music streaming
app. Raw JSON files (a song catalog and daily activity logs) are loaded by an
**idempotent Python ETL** into a **PostgreSQL star schema**. The load is then
checked with row counts, match coverage and repeated runs.

Built as part of the [Analytics Starter](https://z2h-academy.com/es/roadmap/analytics-starter)
project by Z2H Academy.

**Stack:** PostgreSQL 16 (Docker Compose) · Python · pandas · psycopg2 ·
Jupyter / JupySQL

---

## The question it answers

Melodix records every click in its app, but the logs can't be queried as they
are. This warehouse makes questions like these easy to answer in SQL:

- *Which songs and artists do users play the most?*
- *When do people listen (hour of the day, day of the week)?*
- *How do free and paid users behave?*

## Data model

The **grain** of the fact table is **one song play**: one row per `NextSong`
event.

```mermaid
erDiagram
    songplays }o--|| users   : "user_id"
    songplays }o--|| time    : "start_time"
    songplays }o--o| songs   : "song_id"
    songplays }o--o| artists : "artist_id"

    songplays {
        bigint    songplay_id PK "identity (surrogate)"
        timestamp start_time  FK
        int       user_id     FK
        varchar   level
        varchar   song_id     FK "nullable"
        varchar   artist_id   FK "nullable"
        int       session_id
        varchar   location
        varchar   user_agent
    }
    users {
        int     user_id PK
        varchar first_name
        varchar last_name
        varchar gender
        varchar level
    }
    songs {
        varchar song_id PK
        varchar title
        varchar artist_id
        int     year
        numeric duration
    }
    artists {
        varchar artist_id PK
        varchar name
        varchar location
        numeric latitude
        numeric longitude
    }
    time {
        timestamp start_time PK
        int hour
        int day
        int week
        int month
        int year
        int weekday
    }
```

- **Fact table:** `songplays`. Its primary key is a database-generated identity.
  The **natural event key** `(start_time, user_id, session_id)` is enforced
  with a `UNIQUE` constraint.
- **Dimensions:** `users`, `songs`, `artists` and `time`, keyed by their
  natural (business) keys.
- **Integrity:** 4 foreign keys from the fact table to the dimensions, plus
  indexes on `user_id`, `song_id` and `artist_id`.

## Pipeline

```text
data/song_data/*.json ─┐                     ┌─► songs, artists
                       ├─► etl.py ─► Postgres ┤
data/log_data/*.json  ─┘                     └─► time, users, songplays
```

1. **Extract.** Read 160 song JSON files and 30 daily JSONL log files.
2. **Transform.**
   - Keep only `NextSong` events.
   - Convert the epoch-millisecond `ts` to a UTC timestamp and split it into
     time attributes.
   - Cast pandas/NumPy values to native Python types.
3. **Load.** Load the dimensions first and the fact table last.
   - Each event's `song_id` and `artist_id` are resolved with a **lookup** by
     title, artist name and duration (±0.01 s tolerance).
   - Events for songs outside the catalog keep `NULL`.

### Why the ETL is idempotent

Every insert is an upsert on a natural key:

| Table | On conflict |
|---|---|
| `songs`, `artists`, `time` | `DO NOTHING` |
| `users` | `DO UPDATE` the `level` (free ↔ paid can change) |
| `songplays` | `DO UPDATE ... COALESCE`: fills a missing `song_id` / `artist_id`, never overwrites a match with `NULL` |

Running the pipeline again, or running a different process (a notebook) over
the same data, adds no rows and loses no information.

## Results

| Table | Rows |
|---|---|
| `songplays` | 7,061 |
| `time` | 7,045 |
| `users` | 100 |
| `songs` | 160 |
| `artists` | 64 |

- **7,061** = every `NextSong` event out of 8,248 raw events (2025-01-01 to
  2025-01-30).
- **7,045** time rows, because 16 timestamps repeat and are deduplicated by the
  primary key.
- **Song-match coverage:** 4,544 matched (**64.35%**) and 2,517 unmatched. The
  unmatched events are plays of songs that are not in the catalog, and keeping
  them with `NULL` keys is intentional.

### How it was verified

- **Reconciliation:** source files → table counts match the expected values.
- **Coverage:** matched vs. unmatched events, as shown above.
- **Integrity:** rejection tests showed that an orphan FK, a duplicate PK and a
  manual `songplay_id` are all refused.
- **Idempotency:**
  - the data went through 4 runs from 3 different processes (`etl.py` twice,
    `etl.ipynb`, `etl-dev.ipynb`);
  - every count stayed the same.
- **Sample rows and counts:** `test.ipynb`.

## How to run it

Requirements: Docker with Compose, and Python 3.11+.

```bash
# 1. Database (PostgreSQL 16 in a container)
docker compose up -d
docker compose ps                      # wait for "healthy"

# 2. Python environment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                   # local connection settings

# 3. Create the schema (drops and recreates the tables)
.venv/bin/python create_tables.py

# 4. Load the data (safe to re-run)
.venv/bin/python etl.py

# 5. Verify
.venv/bin/jupyter nbconvert --to notebook --execute --inplace test.ipynb
```

`docker compose down` stops the database and keeps the data.
`docker compose down -v` also deletes the warehouse.

## Repository layout

| File | Purpose |
|---|---|
| `compose.yaml` | PostgreSQL 16 service with a healthcheck and a named volume |
| `sql_queries.py` | All SQL: `DROP`, `CREATE`, indexes, upserts and the song lookup |
| `create_tables.py` | Creates the database if needed and resets the schema in one transaction |
| `etl.py` | The ETL script |
| `etl.ipynb` | Step-by-step ETL on one file of each dataset |
| `etl-dev.ipynb` | Full pipeline in a notebook, parameterized with `PG_*` variables |
| `test.ipynb` | Verification: sample rows, row counts and match coverage |
| `data/` | Synthetic source data (read-only) |

## Design decisions

| Decision | Why |
|---|---|
| `songplay_id` is `GENERATED ALWAYS AS IDENTITY` | The database assigns ids. A Python counter restarts on every run and collides across processes |
| `UNIQUE (start_time, user_id, session_id)` | The natural event key is what makes the load idempotent. The surrogate id alone would accept duplicates |
| `duration` is `numeric`, lookup tolerance is 0.01 s | Exact decimals. The catalog and the player log may round differently |
| Dimensions are created and loaded before the fact table | Foreign keys need the referenced rows to exist |
| `lock_timeout = 5s` on schema reset | Fails fast instead of hanging if a notebook holds a lock |
| `CREATE DATABASE` with `autocommit` | It cannot run inside a transaction |

## Limitations and next steps

- **Row-by-row lookup.** One query per event is fine for 7k rows but would not
  scale. At volume, load into a staging table (`COPY`) and resolve keys with a
  single set-based `JOIN`.
- **Name-based matching.** Small differences in a title or artist name (case,
  accents, "feat.") prevent a match. Normalizing names, or using stable ids
  from the source, would improve coverage.
- **No history in `users`.** `level` is overwritten, so the warehouse does not
  record *when* a user upgraded. A type-2 slowly changing dimension would keep
  it.
- **Synthetic, small dataset.** It is useful to validate the design, but it
  does not show the messiness of real data.

## Dataset

The data is fully synthetic (CC0). It was generated in UTC from a fixed seed,
so every count above is reproducible.

| Source | Path | Files | Grain |
|---|---|---|---|
| Song catalog | `data/song_data/<A>/<B>/<C>/<song_id>.json` | 160 | one song per file |
| App activity | `data/log_data/2025/01/2025-01-DD-events.json` | 30 | one event per line (JSONL) |
