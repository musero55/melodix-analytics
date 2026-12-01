[English](README.md) | **Español**

# Melodix Analytics — Data warehouse con esquema estrella

Pipeline analítico de punta a punta para **Melodix**, una app ficticia de
streaming de música. Los JSON crudos (un catálogo de canciones y los logs
diarios de actividad) se cargan con un **ETL idempotente en Python** en un
**esquema estrella sobre PostgreSQL**. Después, la carga se comprueba con
conteos, cobertura del match y re-ejecuciones.

Construido como parte del proyecto
[Analytics Starter](https://z2h-academy.com/es/roadmap/analytics-starter) de
Z2H Academy.

**Stack:** PostgreSQL 16 (Docker Compose) · Python · pandas · psycopg2 ·
Jupyter / JupySQL

---

## Qué pregunta responde

Melodix registra cada clic en su app, pero los logs no se pueden consultar tal
cual. Este warehouse permite responder fácilmente en SQL preguntas como estas:

- *¿Qué canciones y artistas se escuchan más?*
- *¿Cuándo escucha la gente (hora del día, día de la semana)?*
- *¿Cómo se comportan los usuarios free frente a los de pago?*

## Modelo de datos

El **grano** de la tabla de hechos es **una reproducción**: una fila por cada
evento `NextSong`.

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

- **Tabla de hechos:** `songplays`. Su clave primaria es un identificador que
  genera la base de datos. La **clave natural del evento**
  `(start_time, user_id, session_id)` está protegida con una restricción
  `UNIQUE`.
- **Dimensiones:** `users`, `songs`, `artists` y `time`, con sus claves
  naturales (de negocio).
- **Integridad:** 4 claves foráneas de la tabla de hechos a las dimensiones,
  más índices en `user_id`, `song_id` y `artist_id`.

## Pipeline

```text
data/song_data/*.json ─┐                     ┌─► songs, artists
                       ├─► etl.py ─► Postgres ┤
data/log_data/*.json  ─┘                     └─► time, users, songplays
```

1. **Extract.** Lee 160 JSON de canciones y 30 ficheros JSONL de logs diarios.
2. **Transform.**
   - Se queda solo con los eventos `NextSong`.
   - Convierte `ts` (epoch en milisegundos) a un timestamp UTC y lo descompone
     en atributos de tiempo.
   - Convierte los valores de pandas/NumPy a tipos nativos de Python.
3. **Load.** Carga primero las dimensiones y al final la tabla de hechos.
   - El `song_id` y el `artist_id` de cada evento se resuelven con un
     **lookup** por título, nombre del artista y duración (tolerancia de
     ±0,01 s).
   - Los eventos de canciones que no están en el catálogo quedan en `NULL`.

### Por qué el ETL es idempotente

Cada inserción es un UPSERT sobre una clave natural:

| Tabla | Si hay conflicto |
|---|---|
| `songs`, `artists`, `time` | `DO NOTHING` |
| `users` | `DO UPDATE` del `level` (free ↔ paid puede cambiar) |
| `songplays` | `DO UPDATE ... COALESCE`: rellena un `song_id` / `artist_id` que falte y nunca sustituye un match por `NULL` |

Volver a ejecutar el pipeline, o ejecutar otro proceso (un notebook) sobre los
mismos datos, no añade filas ni pierde información.

## Resultados

| Tabla | Filas |
|---|---|
| `songplays` | 7.061 |
| `time` | 7.045 |
| `users` | 100 |
| `songs` | 160 |
| `artists` | 64 |

- **7.061** = todos los eventos `NextSong` de los 8.248 eventos crudos (del
  2025-01-01 al 2025-01-30).
- **7.045** filas en `time`, porque 16 timestamps se repiten y la clave
  primaria los deduplica.
- **Cobertura del match:** 4.544 con match (**64,35 %**) y 2.517 sin match.
  Los eventos sin match son reproducciones de canciones que no están en el
  catálogo, y conservarlos con claves `NULL` es intencional.

### Cómo se verificó

- **Reconciliación:** de los ficheros de origen a los conteos de las tablas,
  todo coincide con lo esperado.
- **Cobertura:** eventos con y sin match, como se muestra arriba.
- **Integridad:** pruebas de rechazo que demostraron que se rechazan una FK
  huérfana, una PK duplicada y un `songplay_id` puesto a mano.
- **Idempotencia:**
  - los datos pasaron por 4 ejecuciones de 3 procesos distintos (`etl.py` dos
    veces, `etl.ipynb` y `etl-dev.ipynb`);
  - todos los conteos se mantuvieron iguales.
- **Filas de muestra y conteos:** `test.ipynb`.

## Cómo ejecutarlo

Requisitos: Docker con Compose y Python 3.11+.

```bash
# 1. Base de datos (PostgreSQL 16 en un contenedor)
docker compose up -d
docker compose ps                      # esperar a "healthy"

# 2. Entorno de Python
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                   # configuración de conexión local

# 3. Crear el esquema (borra y vuelve a crear las tablas)
.venv/bin/python create_tables.py

# 4. Cargar los datos (se puede volver a ejecutar)
.venv/bin/python etl.py

# 5. Verificar
.venv/bin/jupyter nbconvert --to notebook --execute --inplace test.ipynb
```

`docker compose down` detiene la base y conserva los datos.
`docker compose down -v` además borra el warehouse.

## Estructura del repositorio

| Archivo | Para qué sirve |
|---|---|
| `compose.yaml` | Servicio PostgreSQL 16 con healthcheck y volumen con nombre |
| `sql_queries.py` | Todo el SQL: `DROP`, `CREATE`, índices, UPSERTs y el lookup de canciones |
| `create_tables.py` | Crea la base si hace falta y resetea el esquema en una sola transacción |
| `etl.py` | El script del ETL |
| `etl.ipynb` | El ETL paso a paso con un fichero de cada dataset |
| `etl-dev.ipynb` | El pipeline completo en un notebook, parametrizado con variables `PG_*` |
| `test.ipynb` | Verificación: filas de muestra, conteos y cobertura del match |
| `data/` | Datos de origen sintéticos (solo lectura) |

## Decisiones de diseño

| Decisión | Por qué |
|---|---|
| `songplay_id` es `GENERATED ALWAYS AS IDENTITY` | Los ids los asigna la base de datos. Un contador de Python vuelve a empezar en cada ejecución y choca entre procesos |
| `UNIQUE (start_time, user_id, session_id)` | La clave natural del evento es lo que hace la carga idempotente. Con solo el id surrogate se aceptarían duplicados |
| `duration` es `numeric` y el lookup tiene una tolerancia de 0,01 s | Decimales exactos. El catálogo y el log del reproductor pueden redondear distinto |
| Las dimensiones se crean y se cargan antes que la tabla de hechos | Las claves foráneas necesitan que existan las filas a las que apuntan |
| `lock_timeout = 5s` al resetear el esquema | Falla rápido en lugar de quedarse colgado si un notebook tiene un bloqueo |
| `CREATE DATABASE` con `autocommit` | No se puede ejecutar dentro de una transacción |

## Límites y siguientes pasos

- **Lookup fila a fila.** Una consulta por evento funciona con 7.000 filas,
  pero no escalaría. Con volumen, lo adecuado es cargar en una tabla staging
  (`COPY`) y resolver las claves con un único `JOIN` sobre el conjunto.
- **Emparejamiento por nombre.** Pequeñas diferencias en el título o el nombre
  del artista (mayúsculas, acentos, "feat.") impiden el match. Normalizar los
  nombres, o usar ids estables del origen, mejoraría la cobertura.
- **Sin historial en `users`.** `level` se sobrescribe, así que el warehouse no
  registra *cuándo* pasó un usuario a pago. Una dimensión lentamente cambiante
  de tipo 2 lo conservaría.
- **Dataset sintético y pequeño.** Sirve para validar el diseño, pero no
  refleja el desorden de los datos reales.

## Dataset

Los datos son totalmente sintéticos (CC0). Se generaron en UTC a partir de una
semilla fija, así que todos los conteos de arriba son reproducibles.

| Fuente | Ruta | Archivos | Grano |
|---|---|---|---|
| Catálogo de canciones | `data/song_data/<A>/<B>/<C>/<song_id>.json` | 160 | una canción por archivo |
| Actividad de la app | `data/log_data/2025/01/2025-01-DD-events.json` | 30 | un evento por línea (JSONL) |
