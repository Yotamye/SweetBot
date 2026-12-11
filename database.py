"""Apply SweetBot's SQL migrations to a configured MySQL database."""

import hashlib
import os
from pathlib import Path


MIGRATIONS = Path(__file__).with_name("migrations")
MIGRATION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migration (
    name VARCHAR(255) PRIMARY KEY,
    checksum BINARY(32) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def load_settings(path=".env"):
    allowed = {"MYSQL_HOST", "MYSQL_PORT", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_SSL_CA",
               "SWEETBOT_FILE_DIRECTORY", "SWEETBOT_PUBLIC_URL"}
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
    required = ("MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")
    missing = [name for name in required if not env.get(name)]
    if missing:
        raise ValueError("Set " + ", ".join(missing) + " before connecting to MySQL.")
    options = {
        "host": env.get("MYSQL_HOST", "127.0.0.1"),
        "port": int(env.get("MYSQL_PORT", "3306")),
        "database": env["MYSQL_DATABASE"],
        "user": env["MYSQL_USER"],
        "password": env["MYSQL_PASSWORD"],
        "connection_timeout": 10,
        "time_zone": "+00:00",
        "autocommit": True,
    }
    if env.get("MYSQL_SSL_CA"):
        options.update(ssl_ca=env["MYSQL_SSL_CA"], ssl_verify_cert=True, ssl_verify_identity=True)
    return options


def migrate(connection, directory=MIGRATIONS):
    """Apply pending files in order; each file must be safe to retry after partial DDL."""
    paths = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not paths:
        raise ValueError(f"No migrations found in {directory}.")
    lock = "sweetbot:" + hashlib.sha256(connection.database.encode()).hexdigest()[:40]
    with connection.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, %s)", (lock, 15))
        if cursor.fetchone()[0] != 1:
            raise RuntimeError("Could not acquire the SweetBot migration lock.")
        try:
            cursor.execute(MIGRATION_TABLE)
            cursor.execute("SELECT name, checksum FROM schema_migration ORDER BY name")
            applied = cursor.fetchall()
            migrations = [(path.name, path.read_bytes()) for path in paths]
            known = [(name, hashlib.sha256(sql).digest()) for name, sql in migrations]
            if applied != known[:len(applied)]:
                raise RuntimeError("Applied MySQL migrations differ from the SQL files on disk.")
            pending = []
            for (name, sql), (_, checksum) in zip(migrations[len(applied):], known[len(applied):]):
                cursor.execute(sql.decode("utf-8"), map_results=True)
                while cursor.nextset():
                    # Drain results so later statement errors surface before recording the migration.
                    if cursor.with_rows:
                        cursor.fetchall()
                cursor.execute("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)", (name, checksum))
                pending.append(name)
            return pending
        finally:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock,))
            cursor.fetchone()


def main():
    try:
        from mysql.connector import Error, connect
    except ImportError:
        raise SystemExit("Install the MySQL tools with python -m pip install -r requirements-db.txt.") from None
    try:
        load_settings()
        with connect(**connection_options(os.environ)) as connection:
            applied = migrate(connection)
    except (Error, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    print("Applied: " + ", ".join(applied) if applied else "Database schema is up to date.")


if __name__ == "__main__":
    main()
