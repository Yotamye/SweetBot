import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call

from database import MIGRATION_TABLE, SCHEMA_LOCK, connection_options, migrate


class MigrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.first = "CREATE TABLE example (id INT);"
        self.second = "CREATE TABLE example_two (id INT);"
        (self.directory / "002_next.sql").write_text(self.second)
        (self.directory / "001_first.sql").write_text(self.first)
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.cursor.fetchall.return_value = []

    def checksum(self, sql):
        return hashlib.sha256(sql.encode()).digest()

    def test_runs_pending_files_in_order_inside_one_transaction(self):
        self.assertEqual(migrate(self.connection, self.directory), ["001_first.sql", "002_next.sql"])
        self.connection.transaction.assert_called_once_with()
        self.assertEqual(self.cursor.execute.call_args_list, [
            call("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,)),
            call("CREATE SCHEMA IF NOT EXISTS sweetbot"),
            call("REVOKE ALL ON SCHEMA sweetbot FROM PUBLIC"),
            call("SET LOCAL search_path = sweetbot"),
            call(MIGRATION_TABLE),
            call("SELECT name, checksum FROM schema_migration ORDER BY name"),
            call(self.first),
            call("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)",
                 ("001_first.sql", self.checksum(self.first))),
            call(self.second),
            call("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)",
                 ("002_next.sql", self.checksum(self.second))),
        ])

    def test_skips_applied_files_and_rejects_edits(self):
        self.cursor.fetchall.return_value = [("001_first.sql", self.checksum(self.first))]
        self.assertEqual(migrate(self.connection, self.directory), ["002_next.sql"])
        self.assertNotIn(call(self.first), self.cursor.execute.call_args_list)
        self.cursor.fetchall.return_value = [("001_first.sql", self.checksum("different SQL"))]
        with self.assertRaisesRegex(RuntimeError, "differ"):
            migrate(self.connection, self.directory)

    def test_failed_statement_exits_transaction_with_error(self):
        def execute(sql, params=None):
            if sql == self.second:
                raise RuntimeError("statement failed")
        self.cursor.execute.side_effect = execute
        with self.assertRaisesRegex(RuntimeError, "statement failed"):
            migrate(self.connection, self.directory)
        context = self.connection.transaction.return_value
        self.assertIs(context.__exit__.call_args.args[0], RuntimeError)


class ConnectionOptionsTests(unittest.TestCase):
    def test_missing_database_url_has_an_actionable_error(self):
        with self.assertRaisesRegex(ValueError, "DATABASE_URL"):
            connection_options({})

    def test_supabase_transaction_pooler_uses_no_prepared_statements(self):
        options = connection_options({"DATABASE_URL": "postgresql://postgres@localhost/sweetbot?sslmode=require"})
        self.assertIn("sslmode=require", options["conninfo"])
        self.assertIsNone(options["prepare_threshold"])

    def test_accepts_the_supabase_vercel_integration_url(self):
        pooler_url = "postgresql://postgres.demo@aws-0-us-east-1.pooler.supabase.com:6543/postgres?sslmode=require"
        integration_url = pooler_url + "&supa=base-pooler.x"
        self.assertEqual(connection_options({"POSTGRES_URL": integration_url})["conninfo"], pooler_url)
        local_url = "postgresql://sweetbot@localhost/sweetbot"
        options = connection_options({"POSTGRES_URL": integration_url, "DATABASE_URL": local_url})
        self.assertEqual(options["conninfo"], local_url)
