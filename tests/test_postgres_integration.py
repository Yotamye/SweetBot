import os
import unittest
from uuid import uuid4

from database import connection_options, migrate


@unittest.skipUnless(os.getenv("SWEETBOT_TEST_POSTGRES") == "1", "requires a disposable Postgres database")
class PostgresSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from psycopg import Error, connect

        cls.db_error = Error
        cls.connection = connect(**connection_options(os.environ))
        cls.addClassCleanup(cls.connection.close)
        migrate(cls.connection)

    def setUp(self):
        self.connection.autocommit = False
        self.addCleanup(setattr, self.connection, "autocommit", True)
        self.addCleanup(self.connection.rollback)
        self.cursor = self.connection.cursor()
        self.addCleanup(self.cursor.close)
        self.cursor.execute("SET LOCAL search_path = sweetbot")

    def assert_db_error(self, operation, *args):
        with self.assertRaises(self.db_error), self.connection.transaction():
            operation(*args)

    def add_user(self):
        self.cursor.execute('INSERT INTO "user" (auth_subject) VALUES (%s) RETURNING id', (uuid4().hex,))
        return self.cursor.fetchone()[0]

    def add_attachment(self, owner):
        self.cursor.execute(
            "INSERT INTO attachment (user_id, storage_key, mime_type) VALUES (%s, %s, %s) RETURNING id",
            (owner, uuid4().hex, "image/jpeg"),
        )
        return self.cursor.fetchone()[0]

    def add_report(self, owner, attachment, pdf_hash):
        self.cursor.execute(
            """INSERT INTO report (user_id, attachment_id, filename, file_hash, period_start, period_end, source_timezone, page_count)
               VALUES (%s, %s, 'sample.pdf', %s, '2026-11-25', '2026-12-08', 'Asia/Jerusalem', 1) RETURNING id""",
            (owner, attachment, pdf_hash),
        )
        return self.cursor.fetchone()[0]

    def test_migration_is_repeatable(self):
        self.assertEqual(migrate(self.connection), [])

    def test_every_table_has_debug_timestamps_and_updates_them(self):
        self.cursor.execute(
            """SELECT table_name FROM information_schema.tables
               WHERE table_schema = 'sweetbot' AND table_type = 'BASE TABLE'"""
        )
        tables = {table for (table,) in self.cursor.fetchall()}
        self.assertEqual(tables, {
            "user", "profile", "attachment", "report", "glucose_segment", "glucose_reading",
            "pump_event", "meal", "meal_photo", "conversation", "message", "message_attachment",
            "schema_migration", "password_credential", "app_session",
        })
        self.cursor.execute(
            """SELECT event_object_table FROM information_schema.triggers
               WHERE trigger_schema = 'sweetbot' AND trigger_name = 'touch_updated_at'"""
        )
        self.assertEqual({table for (table,) in self.cursor.fetchall()}, tables)
        self.cursor.execute(
            """SELECT table_name FROM information_schema.columns
               WHERE table_schema = 'sweetbot' AND column_name = 'created_at' AND column_default IS NOT NULL"""
        )
        self.assertEqual({table for (table,) in self.cursor.fetchall()}, tables)
        user = self.add_user()
        self.cursor.execute("""UPDATE "user" SET language = 'he' WHERE id = %s""", (user,))
        self.cursor.execute('SELECT created_at, updated_at FROM "user" WHERE id = %s', (user,))
        created, updated = self.cursor.fetchone()
        self.assertGreater(updated, created)

    def test_report_deduplication_and_ownership(self):
        first, second = self.add_user(), self.add_user()
        first_attachment, second_attachment = self.add_attachment(first), self.add_attachment(second)
        pdf_hash = b"x" * 32
        self.add_report(first, first_attachment, pdf_hash)
        self.assert_db_error(self.add_report, first, first_attachment, pdf_hash)
        self.assert_db_error(self.add_report, second, first_attachment, b"y" * 32)
        self.add_report(second, second_attachment, pdf_hash)

    def test_glucose_overlap_is_preserved_and_report_deletion_cleans_up_readings(self):
        owner = self.add_user()
        reports = [self.add_report(owner, self.add_attachment(owner), kind * 32) for kind in (b"a", b"b")]
        segments = []
        for report, glucose in zip(reports, (110, 112)):
            self.cursor.execute("INSERT INTO glucose_segment (report_id, page_number) VALUES (%s, 4) RETURNING id", (report,))
            segment = self.cursor.fetchone()[0]
            segments.append(segment)
            self.cursor.execute(
                "INSERT INTO glucose_reading (segment_id, recorded_at, glucose_mg_dl) VALUES (%s, %s, %s)",
                (segment, "2026-12-01 05:00:00", glucose),
            )
        self.cursor.execute("SELECT COUNT(*) FROM glucose_reading WHERE segment_id IN (%s, %s)", tuple(segments))
        self.assertEqual(self.cursor.fetchone(), (2,))
        self.cursor.execute("DELETE FROM report WHERE id = %s", (reports[0],))
        self.cursor.execute("SELECT COUNT(*) FROM glucose_reading WHERE segment_id IN (%s, %s)", tuple(segments))
        self.assertEqual(self.cursor.fetchone(), (1,))

    def test_pump_actor_distinguishes_user_device_and_unknown(self):
        owner = self.add_user()
        report = self.add_report(owner, self.add_attachment(owner), b"z" * 32)
        for actor in ("user", "device", "unknown"):
            self.cursor.execute(
                """INSERT INTO pump_event (report_id, page_number, occurred_at, event_type, initiated_by, amount)
                   VALUES (%s, 4, '2026-12-01 05:00:00', 'bolus', %s, 1.5)""",
                (report, actor),
            )
        self.cursor.execute("SELECT initiated_by FROM pump_event WHERE report_id = %s", (report,))
        self.assertEqual({actor for (actor,) in self.cursor.fetchall()}, {"user", "device", "unknown"})

    def test_chats_and_meals_enforce_five_owned_photo_slots(self):
        owner, other = self.add_user(), self.add_user()
        self.cursor.execute("INSERT INTO conversation (user_id) VALUES (%s) RETURNING id", (owner,))
        conversation = self.cursor.fetchone()[0]
        self.cursor.execute(
            "INSERT INTO message (user_id, conversation_id, position, role, content) VALUES (%s, %s, 1, 'user', '') RETURNING id",
            (owner, conversation),
        )
        message = self.cursor.fetchone()[0]
        self.cursor.execute("INSERT INTO meal (user_id, name, eaten_at) VALUES (%s, 'Lunch', NOW()) RETURNING id", (owner,))
        meal = self.cursor.fetchone()[0]
        foreign_attachment = self.add_attachment(other)
        photos = [self.add_attachment(owner) for _ in range(6)]
        for statement, parent in (
            ("INSERT INTO message_attachment (user_id, message_id, attachment_id, position) VALUES (%s, %s, %s, %s)", message),
            ("INSERT INTO meal_photo (user_id, meal_id, attachment_id, position) VALUES (%s, %s, %s, %s)", meal),
        ):
            self.assert_db_error(self.cursor.execute, statement, (owner, parent, foreign_attachment, 1))
            for position, photo in enumerate(photos[:5], 1):
                self.cursor.execute(statement, (owner, parent, photo, position))
            self.assert_db_error(self.cursor.execute, statement, (owner, parent, photos[5], 6))
            self.assert_db_error(self.cursor.execute, statement, (owner, parent, photos[5], 5))
