import os
from pathlib import Path

import pandas as pd
import psycopg2

from sql_queries import (
    artist_table_insert,
    song_select,
    song_table_insert,
    songplay_table_insert,
    time_table_insert,
    user_table_insert,
)

# Conexión a PostgreSQL: variables de entorno con valores por defecto.
# Las claves PG_* coinciden con config/shared_database.env del stack de la academia.
DB_CONFIG = {
    "host": os.getenv("PG_HOST", "127.0.0.1"),
    "port": os.getenv("PG_PORT", "5432"),
    "user": os.getenv("PG_USER", "analytics"),
    "password": os.getenv("PG_PASSWORD", "analytics"),
    "connect_timeout": 5,
}

BASE_DIR = Path(__file__).resolve().parent


def _text(value):
    """Convierte un valor de pandas a str o None (evita guardar 'nan')."""
    return None if pd.isna(value) else str(value)


def _number(value):
    """Convierte un valor de pandas a float o None."""
    return None if pd.isna(value) else float(value)


def _datetime(value):
    """Convierte un Timestamp de pandas a datetime de Python."""
    return value.to_pydatetime() if hasattr(value, "to_pydatetime") else value


def process_song_file(cur, filepath):
    """Extrae un archivo JSON de song_data e inserta en 'songs' y 'artists'.

    Parameters
    ----------
    cur : cursor
        cursor de la conexión psycopg2
    filepath : pathlib.Path
        archivo con los metadatos de una canción
    """
    # open song file
    df = pd.read_json(filepath, dtype={"year": int}, lines=True)
    if len(df) != 1:
        raise ValueError(f"{filepath}: se esperaba 1 canción, se encontraron {len(df)}")

    row = df.iloc[0]

    # insert song record
    song_data = [
        str(row["song_id"]),
        str(row["title"]),
        str(row["artist_id"]),
        int(row["year"]),
        float(row["duration"]),
    ]
    cur.execute(song_table_insert, song_data)

    # insert artist record
    artist_data = [
        str(row["artist_id"]),
        str(row["artist_name"]),
        _text(row["artist_location"]),
        _number(row["artist_latitude"]),
        _number(row["artist_longitude"]),
    ]
    cur.execute(artist_table_insert, artist_data)


def process_log_file(cur, filepath):
    """Extrae un archivo JSONL de log_data e inserta en 'time', 'users' y 'songplays'.

    Parameters
    ----------
    cur : cursor
        cursor de la conexión psycopg2
    filepath : pathlib.Path
        archivo con los eventos de la app de un día
    """
    # open log file
    df = pd.read_json(filepath, lines=True)

    # filter by NextSong action
    df = df[df["page"] == "NextSong"].copy()
    if df.empty:
        return

    # convert timestamp column to datetime (UTC, como el epoch en milisegundos)
    t = pd.to_datetime(df["ts"], unit="ms")

    # insert time data records
    # dt.week se eliminó en pandas 2.0 (se usa dt.isocalendar().week, ISO 8601)
    # y dt.weekday está deprecado en pandas 3 (se usa dt.day_of_week: lunes = 0).
    time_rows = [
        (_datetime(ts), int(hour), int(day), int(week), int(month), int(year), int(weekday))
        for ts, hour, day, week, month, year, weekday in zip(
            t,
            t.dt.hour,
            t.dt.day,
            t.dt.isocalendar().week,
            t.dt.month,
            t.dt.year,
            t.dt.day_of_week,
        )
    ]
    cur.executemany(time_table_insert, time_rows)

    # insert user records (level puede cambiar entre eventos: gana el último)
    user_rows = [
        (int(userId), _text(firstName), _text(lastName), _text(gender), _text(level))
        for userId, firstName, lastName, gender, level in zip(
            df["userId"], df["firstName"], df["lastName"], df["gender"], df["level"]
        )
    ]
    cur.executemany(user_table_insert, user_rows)

    # insert songplay records
    df["ts"] = t
    for row in df.itertuples(index=False):
        # get songid and artistid from song and artist tables
        cur.execute(song_select, (_text(row.song), _text(row.artist), _number(row.length)))
        results = cur.fetchone()

        if results:
            songid, artistid = results
        else:
            songid, artistid = None, None

        # insert songplay record: songplay_id lo genera PostgreSQL (IDENTITY)
        songplay_data = [
            _datetime(row.ts),
            int(row.userId),
            _text(row.level),
            songid,
            artistid,
            int(row.sessionId),
            _text(row.location),
            _text(row.userAgent),
        ]
        cur.execute(songplay_table_insert, songplay_data)


def process_data(cur, conn, filepath, func):
    """Recorre los JSON de `filepath` y ejecuta `func` con cada archivo.

    Los archivos se procesan en orden alfabético para que la ejecución sea
    determinista; la idempotencia no depende del orden porque las inserciones
    usan ON CONFLICT sobre claves naturales.

    Parameters
    ----------
    cur : cursor
        cursor de la conexión psycopg2
    conn : connection
        conexión psycopg2 (se hace commit después de cada archivo)
    filepath : str | pathlib.Path
        directorio con los archivos JSON
    func : callable
        función que procesa un archivo (process_song_file o process_log_file)
    """
    all_files = sorted(Path(filepath).rglob("*.json"))
    num_files = len(all_files)
    print(f"{num_files} files found in {filepath}")

    for i, datafile in enumerate(all_files, 1):
        func(cur, datafile)
        conn.commit()
        print(f"{i}/{num_files} files processed.")


def main():
    conn = psycopg2.connect(dbname=os.getenv("PG_DB", "analytics_wh"), **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            process_data(cur, conn, filepath=BASE_DIR / "data/song_data", func=process_song_file)
            process_data(cur, conn, filepath=BASE_DIR / "data/log_data", func=process_log_file)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
