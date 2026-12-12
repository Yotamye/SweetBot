"""Apply SweetBot's SQL migrations to an isolated PostgreSQL schema."""

import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit


MIGRATIONS = Path(__file__).with_name("migrations")
SCHEMA_LOCK = 73620123731047
MIGRATION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migration (
    name TEXT PRIMARY KEY,
    checksum BYTEA NOT NULL,
    created_at TIMESTAMP(6) NOT NULL DEFAULT timezone('UTC', clock_timestamp()),
    updated_at TIMESTAMP(6) NOT NULL DEFAULT timezone('UTC', clock_timestamp())
)
"""


def load_settings(path=".env"):
    allowed = {"DATABASE_URL", "POSTGRES_URL", "SWEETBOT_FILE_DIRECTORY", "SWEETBOT_PUBLIC_URL", "SWEETBOT_S3_BUCKET",
               "SWEETBOT_SUPABASE_BUCKET", "SUPABASE_URL", "SUPABASE_SECRET_KEY",
               "SWEETBOT_S3_ENDPOINT", "SWEETBOT_S3_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"}
    config = Path(path)
    if config.is_file():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in allowed:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    value = value[1:-1]
                os.environ.setdefault(key.strip(), value)


def connection_options(env):
    url = env.get("DATABASE_URL") or env.get("POSTGRES_URL")
    if not url:
        raise ValueError("Set DATABASE_URL to your Supabase or local PostgreSQL connection string.")
    if url.startswith(("postgresql://", "postgres://")):
        parts = urlsplit(url)
        if (parts.hostname or "").endswith(".pooler.supabase.com"):
            # The Vercel integration adds a pooler hint that libpq does not accept.
            query = "&".join(part for part in parts.query.split("&") if not part.startswith("supa="))
            url = parts._replace(query=query).geturl()
    return {
        "conninfo": url,
        "connect_timeout": 10,
        "autocommit": True,
        "prepare_threshold": None,  # Supabase's transaction pooler does not support prepared statements.
    }


def migrate(connection, directory=MIGRATIONS):
    """Apply pending, immutable SQL files in a single PostgreSQL transaction."""
    paths = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not paths:
        raise ValueError(f"No migrations found in {directory}.")
    migrations = [(path.name, path.read_bytes()) for path in paths]
    known = [(name, hashlib.sha256(sql).digest()) for name, sql in migrations]
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        cursor.execute("CREATE SCHEMA IF NOT EXISTS sweetbot")
        cursor.execute("REVOKE ALL ON SCHEMA sweetbot FROM PUBLIC")
        cursor.execute("SET LOCAL search_path = sweetbot")
        cursor.execute(MIGRATION_TABLE)
        cursor.execute("SELECT name, checksum FROM schema_migration ORDER BY name")
        applied = cursor.fetchall()
        if applied != known[:len(applied)]:
            raise RuntimeError("Applied PostgreSQL migrations differ from the SQL files on disk.")
        for (name, sql), (_, checksum) in zip(migrations[len(applied):], known[len(applied):]):
            cursor.execute(sql.decode("utf-8"))
            cursor.execute("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)", (name, checksum))
    return [name for name, _ in migrations[len(applied):]]


def main():
    try:
        from psycopg import Error, connect
    except ImportError:
        raise SystemExit("Install the database driver with python -m pip install -r requirements.txt.") from None
    try:
        load_settings()
        with connect(**connection_options(os.environ)) as connection:
            applied = migrate(connection)
    except (Error, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    print("Applied: " + ", ".join(applied) if applied else "Database schema is up to date.")


if __name__ == "__main__":
    main()
