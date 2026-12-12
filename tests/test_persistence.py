import os
import tempfile
import unittest
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from database import connection_options, migrate
from persistence import RequestError, Store, utc_time, username


class InputTests(unittest.TestCase):
    def test_normalizes_account_name(self):
        self.assertEqual(username(" Example@Local "), "example@local")
        with self.assertRaises(ValueError):
            username("a/../b")

    def test_converts_local_times_without_silently_moving_spring_gap(self):
        timezone = ZoneInfo("America/New_York")
        self.assertEqual(utc_time("2026-03-08T03:30", timezone), datetime(2026, 3, 8, 7, 30))
        with self.assertRaises(ValueError):
            utc_time("2026-03-08T02:30", timezone)


@unittest.skipUnless(os.getenv("SWEETBOT_TEST_POSTGRES") == "1", "requires a disposable Postgres database")
class PersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from psycopg import connect

        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.store = Store(connection_options(os.environ), directory.name)
        with connect(**cls.store.options) as connection:
            migrate(connection)
        cls.names = [uuid4().hex for _ in range(2)]
        for name in cls.names:
            cls.store.account(name, "A temporary test passphrase", "Asia/Jerusalem")

    def sign_in(self, index):
        token = self.store.login(self.names[index], "A temporary test passphrase")
        return token, self.store.user(token)

    def test_login_rejects_wrong_password_and_logout_revokes_token(self):
        with self.assertRaises(RequestError):
            self.store.login(self.names[0], "The wrong password")
        token, user = self.sign_in(0)
        self.assertEqual(user["name"], self.names[0])
        self.store.logout(token)
        self.assertIsNone(self.store.user(token))

    def test_registration_creates_account_and_session_and_rejects_duplicate(self):
        name = uuid4().hex
        password = "A temporary registration passphrase"
        token = self.store.account(name.upper(), password, "Asia/Jerusalem", language="he", start_session=True)
        user = self.store.user(token)
        self.assertEqual((user["name"], user["timezone"], user["language"]), (name, "Asia/Jerusalem", "he"))
        self.assertEqual(self.store.reports(user), [])
        with self.assertRaises(RequestError) as duplicate:
            self.store.account(name, "Another temporary passphrase", "UTC", start_session=True)
        self.assertEqual(duplicate.exception.status, 409)
        signed_in = self.store.user(self.store.login(name, password))
        self.assertEqual(signed_in["id"], user["id"])

    def test_registration_rejects_invalid_password_and_time_zone(self):
        name = uuid4().hex
        for password, timezone in (("short", "UTC"), ("A temporary registration passphrase", "Invalid/Timezone")):
            with self.assertRaises(RequestError) as invalid:
                self.store.account(name, password, timezone, start_session=True)
            self.assertEqual(invalid.exception.status, 400)
        with self.assertRaises(RequestError) as missing:
            self.store.login(name, "A temporary registration passphrase")
        self.assertEqual(missing.exception.status, 401)

    def test_profile_and_meal_are_private(self):
        _, first = self.sign_in(0)
        _, second = self.sign_in(1)
        self.store.profile(first["id"], {"age": 30, "ratio": 12})
        self.assertEqual(self.store.profile(first["id"])[0]["ratio"], 12)
        self.assertEqual(self.store.profile(second["id"]), [])
        record = {"name": "Test meal", "at": "2026-11-25T12:30"}
        meal = self.store.save_meal(first, record)
        self.assertNotIn(meal, self.store.meals(second))
        with self.assertRaises(RequestError):
            self.store.delete(second["id"], "meal", meal["id"])

    def test_reimport_backfills_weekly_glucose_and_preserves_report_ownership(self):
        _, user = self.sign_in(0)
        _, other = self.sign_in(1)
        common = {"segments": [[[720, 100], [725, 125]]], "events": [[730, "bolus", .5, 1]], "page": 1}
        data = b"%PDF-" + uuid4().bytes
        parsed = {"start": "2026-11-25", "end": "2026-11-26", "pages": 1, "days": {
            "2026-11-25": {**common, "source": "daily"}, "2026-11-26": {**common, "source": "weekly"},
        }}
        original = {**parsed, "days": {"2026-11-25": parsed["days"]["2026-11-25"]}}
        report_id = self.store.save_report(user, "test.pdf", data, original)
        self.assertEqual(list(self.store.reports(user, report_id)[0]["days"]), ["2026-11-25"])
        self.assertEqual(report_id, self.store.save_report(user, "test.pdf", data, parsed))
        self.assertEqual(report_id, self.store.save_report(user, "test.pdf", data, parsed))
        report = self.store.reports(user, report_id)[0]
        daily, weekly = (report["days"][day] for day in ("2026-11-25", "2026-11-26"))
        self.assertEqual((daily["source"], weekly["source"]), ("daily", "weekly"))
        self.assertEqual(daily["segments"], common["segments"])
        self.assertEqual(weekly["segments"], common["segments"])
        self.assertEqual(daily["events"], common["events"])
        self.assertEqual(weekly["events"], [])
        attachment = int(report["original"].rsplit("/", 1)[1])
        self.assertEqual(self.store.file(user["id"], attachment), ("application/pdf", data))
        with self.assertRaises(RequestError):
            self.store.file(other["id"], attachment)
        self.store.delete(user["id"], "report", report_id)
        self.assertEqual(self.store.reports(user, report_id), [])

    def test_chat_keeps_five_photos_in_order_and_denies_other_accounts(self):
        _, user = self.sign_in(0)
        _, other = self.sign_in(1)
        photos = [b"\xff\xd8\xff" + bytes([number]) for number in range(5)]
        conversation = self.store.new_conversation(user["id"])
        position = self.store.save_chat(user["id"], conversation, "Meal", photos)
        self.assertEqual(len(self.store.conversations(user["id"], conversation)["messages"]), 1)
        self.store.save_reply(user["id"], conversation, position, "Reply")
        thread = self.store.conversations(user["id"], conversation)
        turn = thread["messages"][0]
        ids = [int(photo["url"].rsplit("/", 1)[1]) for photo in turn["photos"]]
        self.assertEqual([self.store.file(user["id"], photo)[1] for photo in ids], photos)
        self.assertEqual(thread["messages"][1]["text"], "Reply")
        with self.assertRaises(RequestError):
            self.store.conversations(other["id"], conversation)
