import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call

from database import MIGRATION_TABLE, connection_options, migrate


class MigrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.first = "CREATE TABLE IF NOT EXISTS example (id INT);"
        self.second = "CREATE TABLE IF NOT EXISTS example_two (id INT);"
        (self.directory / "002_next.sql").write_text(self.second)
        (self.directory / "001_first.sql").write_text(self.first)
        self.connection = MagicMock(database="sweetbot_test")
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (1,)
        self.cursor.fetchall.return_value = []
        self.cursor.nextset.return_value = None

    def checksum(self, sql):
        return hashlib.sha256(sql.encode()).digest()

    def test_runs_pending_migrations_in_order_and_releases_lock(self):
        self.assertEqual(migrate(self.connection, self.directory), ["001_first.sql", "002_next.sql"])
        operations = self.cursor.execute.call_args_list
        self.assertTrue(operations[0].args[0].startswith("SELECT GET_LOCK"))
        self.assertEqual(operations[1:7], [
            call(MIGRATION_TABLE),
            call("SELECT name, checksum FROM schema_migration ORDER BY name"),
            call(self.first, map_results=True),
            call("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)",
                 ("001_first.sql", self.checksum(self.first))),
            call(self.second, map_results=True),
            call("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)",
                 ("002_next.sql", self.checksum(self.second))),
        ])
        self.assertEqual(operations[-1], call("SELECT RELEASE_LOCK(%s)", (operations[0].args[1][0],)))

    def test_resume_skips_applied_files(self):
        self.cursor.fetchall.return_value = [("001_first.sql", self.checksum(self.first))]
        self.assertEqual(migrate(self.connection, self.directory), ["002_next.sql"])
        self.assertNotIn(call(self.first, map_results=True), self.cursor.execute.call_args_list)

    def test_edited_migration_is_rejected(self):
        self.cursor.fetchall.return_value = [("001_first.sql", self.checksum("different SQL"))]
        with self.assertRaisesRegex(RuntimeError, "differ"):
            migrate(self.connection, self.directory)
        self.assertNotIn(call(self.first, map_results=True), self.cursor.execute.call_args_list)

    def test_lock_failure_does_not_attempt_ddl(self):
        self.cursor.fetchone.return_value = (0,)
        with self.assertRaisesRegex(RuntimeError, "migration lock"):
            migrate(self.connection, self.directory)
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_failure_in_later_statement_does_not_record_migration(self):
        self.cursor.nextset.side_effect = RuntimeError("statement failed")
        with self.assertRaisesRegex(RuntimeError, "statement failed"):
            migrate(self.connection, self.directory)
        operations = self.cursor.execute.call_args_list
        self.assertFalse(any("INSERT INTO schema_migration" in item.args[0] for item in operations))
        self.assertTrue(operations[-1].args[0].startswith("SELECT RELEASE_LOCK"))


class ConnectionOptionsTests(unittest.TestCase):
    def test_missing_settings_have_an_actionable_error(self):
        with self.assertRaisesRegex(ValueError, "MYSQL_DATABASE, MYSQL_USER, MYSQL_PASSWORD"):
            connection_options({})

    def test_uses_utc_and_verifies_tls_when_ca_is_configured(self):
        options = connection_options({
            "MYSQL_DATABASE": "sweetbot", "MYSQL_USER": "app", "MYSQL_PASSWORD": "dummy",
            "MYSQL_PORT": "13386", "MYSQL_SSL_CA": "/tmp/certificate.pem",
        })
        self.assertEqual((options["host"], options["port"], options["time_zone"]), ("127.0.0.1", 13386, "+00:00"))
        self.assertTrue(options["ssl_verify_cert"] and options["ssl_verify_identity"])
