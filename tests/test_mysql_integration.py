import os
import unittest
from uuid import uuid4

from database import connection_options, migrate


@unittest.skipUnless(os.getenv("SWEETBOT_TEST_MYSQL") == "1", "requires a disposable MySQL database")
class MySQLSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mysql.connector import Error, connect

        cls.db_error = Error
        cls.connection = connect(**connection_options(os.environ))
        cls.addClassCleanup(cls.connection.close)
        migrate(cls.connection)
        cls.connection.autocommit = False

    def setUp(self):
        self.addCleanup(self.connection.rollback)
        self.cursor = self.connection.cursor()
        self.addCleanup(self.cursor.close)

    def add_user(self):
        self.cursor.execute("INSERT INTO `user` (auth_subject) VALUES (%s)", (uuid4().hex,))
        return self.cursor.lastrowid

    def add_attachment(self, owner):
        self.cursor.execute(
            "INSERT INTO attachment (user_id, storage_key, mime_type) VALUES (%s, %s, %s)",
            (owner, uuid4().hex, "image/jpeg"),
        )
        return self.cursor.lastrowid

    def add_report(self, owner, attachment, pdf_hash):
        self.cursor.execute(
            """INSERT INTO report (user_id, attachment_id, filename, file_hash, period_start, period_end, source_timezone)
               VALUES (%s, %s, 'sample.pdf', %s, '2026-11-25', '2026-12-08', 'Asia/Jerusalem')""",
            (owner, attachment, pdf_hash),
        )
        return self.cursor.lastrowid

    def test_migration_is_repeatable(self):
        self.assertEqual(migrate(self.connection), [])

    def test_every_table_has_debug_timestamps_and_updates_them(self):
        self.cursor.execute(
            """SELECT table_name FROM information_schema.tables
               WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'"""
        )
        tables = {table for (table,) in self.cursor.fetchall()}
        self.assertEqual(tables, {
            "user", "profile", "attachment", "report", "glucose_segment", "glucose_reading",
            "pump_event", "meal", "meal_photo", "conversation", "message", "message_attachment",
            "schema_migration", "password_credential", "app_session",
        })
        self.cursor.execute(
            """SELECT table_name, extra FROM information_schema.columns
               WHERE table_schema = DATABASE() AND column_name = 'updated_at'"""
        )
        self.assertEqual({table for table, extra in self.cursor.fetchall() if "on update" in extra.lower()}, tables)
        self.cursor.execute(
            """SELECT table_name FROM information_schema.columns
               WHERE table_schema = DATABASE() AND column_name = 'created_at' AND column_default IS NOT NULL"""
        )
        self.assertEqual({table for (table,) in self.cursor.fetchall()}, tables)
        user = self.add_user()
        self.cursor.execute("UPDATE `user` SET language = 'he' WHERE id = %s", (user,))
        self.cursor.execute("SELECT created_at, updated_at FROM `user` WHERE id = %s", (user,))
        created, updated = self.cursor.fetchone()
        self.assertGreater(updated, created)

    def test_report_deduplication_and_ownership(self):
        first, second = self.add_user(), self.add_user()
        first_attachment, second_attachment = self.add_attachment(first), self.add_attachment(second)
        pdf_hash = b"x" * 32
        self.add_report(first, first_attachment, pdf_hash)
        with self.assertRaises(self.db_error):
            self.add_report(first, first_attachment, pdf_hash)
        with self.assertRaises(self.db_error):
            self.add_report(second, first_attachment, b"y" * 32)
        self.add_report(second, second_attachment, pdf_hash)

    def test_glucose_overlap_is_preserved_and_report_deletion_cleans_up_readings(self):
        owner = self.add_user()
        reports = [self.add_report(owner, self.add_attachment(owner), kind * 32) for kind in (b"a", b"b")]
        segments = []
        for report, glucose in zip(reports, (110, 112)):
            self.cursor.execute("INSERT INTO glucose_segment (report_id, page_number) VALUES (%s, 4)", (report,))
            segment = self.cursor.lastrowid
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
        self.cursor.execute("INSERT INTO conversation (user_id) VALUES (%s)", (owner,))
        conversation = self.cursor.lastrowid
        self.cursor.execute(
            "INSERT INTO message (user_id, conversation_id, position, role, content) VALUES (%s, %s, 1, 'user', '')",
            (owner, conversation),
        )
        message = self.cursor.lastrowid
        self.cursor.execute("INSERT INTO meal (user_id, name, eaten_at) VALUES (%s, 'Lunch', NOW())", (owner,))
        meal = self.cursor.lastrowid
        foreign_attachment = self.add_attachment(other)
        photos = [self.add_attachment(owner) for _ in range(6)]
        for statement, parent in (
            ("INSERT INTO message_attachment (user_id, message_id, attachment_id, position) VALUES (%s, %s, %s, %s)", message),
            ("INSERT INTO meal_photo (user_id, meal_id, attachment_id, position) VALUES (%s, %s, %s, %s)", meal),
        ):
            with self.assertRaises(self.db_error):
                self.cursor.execute(statement, (owner, parent, foreign_attachment, 1))
            for position, photo in enumerate(photos[:5], 1):
                self.cursor.execute(statement, (owner, parent, photo, position))
            with self.assertRaises(self.db_error):
                self.cursor.execute(statement, (owner, parent, photos[5], 6))
            with self.assertRaises(self.db_error):
                self.cursor.execute(statement, (owner, parent, photos[5], 5))
