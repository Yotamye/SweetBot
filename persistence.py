"""Server-side accounts and data access for SweetBot."""

import argparse
import base64
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from getpass import getpass
from hashlib import sha256, scrypt
import json
import logging
import os
from pathlib import Path
import re
from secrets import compare_digest, token_bytes, token_urlsafe
from typing import NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import connection_options, load_settings, migrate

PROFILE_COLUMNS = {
    "age": "age_years", "height": "height_cm", "weight": "weight_kg",
    "ratio": "carb_grams_per_insulin_unit", "pump": "pump_model",
    "sensor": "sensor_model", "notes": "care_notes",
}
SESSION_SECONDS = 7 * 24 * 60 * 60
JPEG = b"\xff\xd8\xff"
UPLOAD_PREFIX = "staged-uploads/"
UPLOAD_URL_SECONDS = 600
LOGGER = logging.getLogger(__name__)


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Upload(NamedTuple):
    mime: str
    data: bytes
    captured: datetime | None = None


def verify_password(password, salt):
    return scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024**2)


def username(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._@+-]{1,120}", value.strip()):
        raise ValueError("Enter a valid account name.")
    return value.strip().lower()


def utc_time(value, timezone):
    local = datetime.fromisoformat(value)
    if local.tzinfo is not None:
        return local.astimezone(UTC).replace(tzinfo=None)
    aware = local.replace(tzinfo=timezone)
    normalized = aware.astimezone(UTC)
    if normalized.astimezone(timezone).replace(tzinfo=None) != local:
        raise ValueError("This local time does not exist in the account time zone.")
    return normalized.replace(tzinfo=None)


def local_time(value, timezone):
    return value.replace(tzinfo=UTC).astimezone(timezone).replace(tzinfo=None)


def photo_upload(value, captured=None):
    if value is None:
        return None
    data = base64.b64decode(value, validate=True)
    return jpeg_upload(data, captured)


def jpeg_upload(data, captured=None):
    if not data.startswith(JPEG) or len(data) > 4 * 1024**2:
        raise ValueError("Choose a photo SweetBot can convert to a JPEG under 4 MB.")
    return Upload("image/jpeg", data, captured)


class LocalFiles:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def write(self, key, upload):
        with (self.root / key).open("xb") as stream:
            stream.write(upload.data)

    def read(self, key):
        return (self.root / key).read_bytes()

    def delete(self, key):
        (self.root / key).unlink(missing_ok=True)


class S3Files:
    def __init__(self, client, bucket):
        self.client = client
        self.bucket = bucket

    def write(self, key, upload):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=upload.data, ContentType=upload.mime)

    def read(self, key):
        with self.client.get_object(Bucket=self.bucket, Key=key)["Body"] as body:
            return body.read()

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def stage(self, owner, mime, size):
        upload_id = uuid4().hex
        metadata = {"sweetbot-owner": str(owner)}
        url = self.client.generate_presigned_url("put_object", Params={
            "Bucket": self.bucket, "Key": UPLOAD_PREFIX + upload_id, "ContentType": mime,
            "ContentLength": size, "Metadata": metadata,
        }, ExpiresIn=UPLOAD_URL_SECONDS)
        return {"id": upload_id, "url": url,
                "headers": {"Content-Type": mime, "x-amz-meta-sweetbot-owner": str(owner)}}

    def consume(self, owner, upload_id, mime, limit):
        from botocore.exceptions import ClientError

        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise RequestError(400, "Invalid upload reference.")
        key = UPLOAD_PREFIX + upload_id
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404", "NotFound"}:
                raise RequestError(404, "Uploaded file was not found. Please upload it again.") from None
            raise
        with response["Body"] as body:
            if response.get("Metadata", {}).get("sweetbot-owner") != str(owner):
                raise RequestError(404, "Uploaded file was not found. Please upload it again.")
            size = response["ContentLength"]
            if response.get("ContentType") != mime or not 0 < size <= limit:
                raise RequestError(400, "The uploaded file has an invalid type or size.")
            data = body.read(size + 1)
            if len(data) != size:
                raise RequestError(400, "The upload is incomplete. Please upload it again.")
        self.delete(key)
        return data

    def download_url(self, key, mime):
        return self.client.generate_presigned_url("get_object", Params={
            "Bucket": self.bucket, "Key": key, "ResponseContentType": mime,
            "ResponseCacheControl": "private, no-store",
        }, ExpiresIn=60)


class SupabaseFiles:
    def __init__(self, url, secret, bucket):
        origin = urlsplit(url)
        if (origin.scheme != "https" or not origin.hostname or origin.username is not None
                or origin.path not in ("", "/") or origin.query or origin.fragment):
            raise ValueError("Set SUPABASE_URL to the HTTPS origin of the Supabase project.")
        self.service = url.rstrip("/") + "/storage/v1"
        self.secret = secret
        self.bucket = quote(bucket, safe="")

    def request(self, method, path, data=None, mime=None):
        request = Request(self.service + path, data=data, method=method)
        request.add_header("Cache-Control", "no-store")
        if mime:
            request.add_header("Content-Type", mime)
        request.add_unredirected_header("apikey", self.secret)
        try:
            return urlopen(request, timeout=30)
        except HTTPError as error:
            with error:
                try:
                    detail = json.loads(error.read(4096))
                except ValueError:
                    detail = {}
            if error.code == 404 or (isinstance(detail, dict) and str(detail.get("statusCode")) == "404"):
                raise RequestError(404, "File not found.") from None
            LOGGER.warning("Supabase Storage returned HTTP %s for %s.", error.code, method)
        except URLError as error:
            LOGGER.warning("Could not reach Supabase Storage for %s: %s.", method, type(error.reason).__name__)
        raise RequestError(503, "SweetBot server storage is unavailable.")

    def object_path(self, key):
        return f"{self.bucket}/{quote(key, safe='/')}"

    def write(self, key, upload):
        path = "/object/" + self.object_path(key)
        with self.request("POST", path, upload.data, upload.mime):
            pass

    def read(self, key):
        with self.request("GET", "/object/authenticated/" + self.object_path(key)) as response:
            return response.read()

    def delete(self, key):
        data = json.dumps({"prefixes": [key]}).encode()
        with self.request("DELETE", f"/object/{self.bucket}", data, "application/json"):
            pass

    def signed_url(self, path, payload, field):
        with self.request("POST", path, json.dumps(payload).encode(), "application/json") as response:
            signed = json.load(response)[field]
        parts = urlsplit(signed)
        if parts.path != path or parts.scheme or parts.netloc or not parts.query or parts.fragment:
            raise RequestError(503, "SweetBot server storage is unavailable.")
        return self.service + signed

    def stage(self, owner, mime, _size):
        upload_id = uuid4().hex
        key = f"{UPLOAD_PREFIX}{owner}/{upload_id}"
        url = self.signed_url("/object/upload/sign/" + self.object_path(key), {}, "url")
        return {"id": upload_id, "url": url, "headers": {"Content-Type": mime}}

    def consume(self, owner, upload_id, mime, limit):
        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise RequestError(400, "Invalid upload reference.")
        key = f"{UPLOAD_PREFIX}{owner}/{upload_id}"
        try:
            response = self.request("GET", "/object/authenticated/" + self.object_path(key))
        except RequestError as error:
            if error.status == 404:
                raise RequestError(404, "Uploaded file was not found. Please upload it again.") from None
            raise
        with response:
            length = response.headers.get("Content-Length", "")
            if (response.headers.get_content_type() != mime or not length.isdecimal()
                    or not 0 < int(length) <= limit):
                raise RequestError(400, "The uploaded file has an invalid type or size.")
            size = int(length)
            data = response.read(size + 1)
            if len(data) != size:
                raise RequestError(400, "The upload is incomplete. Please upload it again.")
        self.delete(key)
        return data

    def download_url(self, key, _mime):
        return self.signed_url("/object/sign/" + self.object_path(key), {"expiresIn": 60}, "signedURL")


class Store:
    def __init__(self, options, root=None, *, files=None):
        self.options = options
        self.files = files if files is not None else LocalFiles(root)

    @property
    def direct_uploads(self):
        return isinstance(self.files, (S3Files, SupabaseFiles))

    def stage_upload(self, owner, mime, size):
        if not self.direct_uploads:
            raise RequestError(503, "Direct uploads are unavailable.")
        return self.files.stage(owner, mime, size)

    def consume_upload(self, owner, upload_id, mime, limit):
        if not self.direct_uploads:
            raise RequestError(503, "Direct uploads are unavailable.")
        return self.files.consume(owner, upload_id, mime, limit)

    @contextmanager
    def transaction(self):
        from psycopg import connect
        from psycopg.rows import dict_row

        with connect(**self.options, row_factory=dict_row) as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL search_path = sweetbot")
                yield cursor

    def account(self, name, password, timezone, *, language="en", start_session=False):
        from psycopg.errors import UniqueViolation

        try:
            name = username(name)
        except ValueError as error:
            raise RequestError(400, str(error)) from None
        if not isinstance(timezone, str) or not 1 <= len(timezone) <= 64:
            raise RequestError(400, "Enter a valid time zone.")
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise RequestError(400, "Enter a valid time zone.") from None
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            raise RequestError(400, "Choose a password between 12 and 256 characters.")
        if language not in ("en", "he"):
            raise RequestError(400, "Choose English or Hebrew.")
        salt = token_bytes(16)
        digest = verify_password(password, salt)
        with self.transaction() as cur:
            try:
                cur.execute('INSERT INTO "user" (auth_subject,timezone,language) VALUES (%s,%s,%s) RETURNING id',
                            (name, timezone, language))
            except UniqueViolation:
                raise RequestError(409, "That username is already taken.") from None
            user = cur.fetchone()["id"]
            cur.execute("INSERT INTO password_credential (user_id,salt,verifier) VALUES (%s,%s,%s)",
                        (user, salt, digest))
            if start_session:
                return self.new_session(cur, user)

    @staticmethod
    def new_session(cur, user):
        token = token_urlsafe(32)
        cur.execute("DELETE FROM app_session WHERE expires_at <= timezone('UTC', CURRENT_TIMESTAMP)")
        cur.execute("INSERT INTO app_session (token_hash,user_id,expires_at) VALUES (%s,%s,%s)",
                    (sha256(token.encode()).digest(), user, datetime.now(UTC).replace(tzinfo=None)
                     + timedelta(seconds=SESSION_SECONDS)))
        return token

    def login(self, name, password):
        name = username(name)
        if not isinstance(password, str) or not 1 <= len(password) <= 256:
            raise RequestError(401, "Invalid account name or password.")
        with self.transaction() as cur:
            cur.execute("""SELECT u.id, c.salt, c.verifier FROM "user" u
                           JOIN password_credential c ON c.user_id=u.id WHERE u.auth_subject=%s""", (name,))
            row = cur.fetchone()
            candidate = verify_password(password, bytes(row["salt"]) if row else b"\0" * 16)
            if not row or not compare_digest(candidate, row["verifier"]):
                raise RequestError(401, "Invalid account name or password.")
            return self.new_session(cur, row["id"])

    def user(self, token):
        if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        with self.transaction() as cur:
            cur.execute("""SELECT u.id,u.auth_subject,u.timezone,u.language FROM app_session s
                           JOIN "user" u ON u.id=s.user_id
                           WHERE s.token_hash=%s AND s.expires_at > timezone('UTC', CURRENT_TIMESTAMP)""",
                        (sha256(token.encode()).digest(),))
            row = cur.fetchone()
            if row:
                row["name"] = row.pop("auth_subject")
            return row

    def logout(self, token):
        if token:
            with self.transaction() as cur:
                cur.execute("DELETE FROM app_session WHERE token_hash=%s", (sha256(token.encode()).digest(),))

    def file_record(self, owner, attachment):
        with self.transaction() as cur:
            cur.execute("SELECT storage_key,mime_type FROM attachment WHERE id=%s AND user_id=%s",
                        (attachment, owner))
            row = cur.fetchone()
            if not row:
                raise RequestError(404, "File not found.")
        return row["mime_type"], row["storage_key"]

    def file(self, owner, attachment, *, redirect_pdf=False):
        mime, key = self.file_record(owner, attachment)
        if redirect_pdf and self.direct_uploads and mime == "application/pdf":
            return mime, self.files.download_url(key, mime)
        return mime, self.files.read(key)

    @contextmanager
    def upload_transaction(self):
        created = []
        try:
            with self.transaction() as cur:
                yield cur, created
        except BaseException:
            for key in created:
                try:
                    self.files.delete(key)
                except Exception as error:
                    LOGGER.error("Couldn't clean up a failed attachment write: %s", type(error).__name__)
            raise

    def add_file(self, cur, created, owner, upload):
        key = uuid4().hex
        created.append(key)
        self.files.write(key, upload)
        cur.execute("INSERT INTO attachment (user_id,storage_key,mime_type,captured_at) VALUES (%s,%s,%s,%s) RETURNING id",
                    (owner, key, upload.mime, upload.captured))
        return cur.fetchone()["id"]

    def profile(self, owner, values=None):
        columns = list(PROFILE_COLUMNS.values())
        with self.transaction() as cur:
            if values is not None:
                data = tuple(values.get(key) for key in PROFILE_COLUMNS)
                fields = ",".join(columns)
                placeholders = ",".join(["%s"] * len(data))
                update = ",".join(f"{field}=EXCLUDED.{field}" for field in columns)
                cur.execute(f"INSERT INTO profile (user_id,{fields}) VALUES (%s,{placeholders}) "
                            f"ON CONFLICT (user_id) DO UPDATE SET {update}", (owner, *data))
            cur.execute("SELECT " + ",".join(columns) + " FROM profile WHERE user_id=%s", (owner,))
            row = cur.fetchone()
            return [{key: float(row[field]) if row[field] is not None and key in {"age", "height", "weight", "ratio"}
                     else row[field] for key, field in PROFILE_COLUMNS.items()}] if row else []

    def reports(self, user, report_id=None):
        owner, zone = user["id"], ZoneInfo(user["timezone"])
        with self.transaction() as cur:
            cur.execute("SELECT * FROM report WHERE user_id=%s AND (%s::bigint IS NULL OR id=%s)", (owner, report_id, report_id))
            reports = {}
            for row in cur.fetchall():
                generated = row["generated_at"]
                reports[row["id"]] = {
                    "id": str(row["id"]), "name": row["filename"], "start": row["period_start"].isoformat(),
                    "end": row["period_end"].isoformat(), "generated": local_time(generated, zone).isoformat() if generated else None,
                    "importedAt": int(row["created_at"].replace(tzinfo=UTC).timestamp() * 1000),
                    "original": f'/api/files/{row["attachment_id"]}', "days": {}, "sections": {}, "summaries": [],
                    "unit": "mg/dL", "warnings": [], "pages": row["page_count"],
                }
            cur.execute("""SELECT s.id,s.report_id,s.page_number,s.source,g.recorded_at,g.glucose_mg_dl
                           FROM report r JOIN glucose_segment s ON s.report_id=r.id
                           JOIN glucose_reading g ON g.segment_id=s.id
                           WHERE r.user_id=%s AND (%s::bigint IS NULL OR r.id=%s) ORDER BY s.id,g.recorded_at""",
                        (owner, report_id, report_id))
            segments = {}
            for row in cur.fetchall():
                report = reports[row["report_id"]]
                at = local_time(row["recorded_at"], zone)
                key = (row["id"], at.date())
                day = self.report_day(report, at, row["page_number"], row["source"])
                if key not in segments:
                    segments[key] = []
                    day["segments"].append(segments[key])
                segments[key].append([at.hour * 60 + at.minute, row["glucose_mg_dl"]])
            cur.execute("""SELECT e.* FROM report r JOIN pump_event e ON e.report_id=r.id
                           WHERE r.user_id=%s AND (%s::bigint IS NULL OR r.id=%s) ORDER BY e.occurred_at""",
                        (owner, report_id, report_id))
            for row in cur.fetchall():
                at = local_time(row["occurred_at"], zone)
                day = self.report_day(reports[row["report_id"]], at, row["page_number"])
                day["eventPage"] = row["page_number"]
                day["events"].append([at.hour * 60 + at.minute,
                                      "carb" if row["event_type"] == "carb_entry" else "bolus",
                                      float(row["amount"]), row["entry_count"]])
        for report in reports.values():
            if not any(day["segments"] for day in report["days"].values()):
                report["warnings"].append("No readable glucose readings were found in Daily or Weekly Review.")
        return list(reports.values())

    @staticmethod
    def report_day(report, at, page, source="daily"):
        section = "Daily Review" if source == "daily" else "Weekly Review"
        pages = report["sections"].setdefault(section, [])
        if page not in pages:
            pages.append(page)
        return report["days"].setdefault(at.date().isoformat(), {"segments": [], "events": [], "source": source, "page": page})

    @staticmethod
    def save_glucose_segments(cur, report, day, midnight, zone):
        for segment in day["segments"]:
            points = {}
            for minute, value in segment:
                stamp = midnight + timedelta(minutes=minute)
                try:
                    points[utc_time(stamp.isoformat(), zone)] = value
                except ValueError:
                    continue
            if not points:
                continue
            cur.execute("""INSERT INTO glucose_segment (report_id,page_number,source)
                           VALUES (%s,%s,%s) RETURNING id""", (report, day["page"], day["source"]))
            segment_id = cur.fetchone()["id"]
            cur.executemany("INSERT INTO glucose_reading (segment_id,recorded_at,glucose_mg_dl) VALUES (%s,%s,%s)",
                            [(segment_id, at, value) for at, value in points.items()])

    @classmethod
    def add_missing_weekly_glucose(cls, cur, report, zone, days):
        weekly = {text_day: day for text_day, day in days.items() if day["source"] == "weekly" and day["segments"]}
        if not weekly:
            return
        cur.execute("""SELECT DISTINCT ((g.recorded_at AT TIME ZONE 'UTC') AT TIME ZONE %s)::date AS day
                       FROM glucose_reading g JOIN glucose_segment s ON s.id = g.segment_id
                       WHERE s.report_id = %s""", (zone.key, report))
        present = {row["day"].isoformat() for row in cur.fetchall()}
        for text_day in sorted(weekly.keys() - present):
            cls.save_glucose_segments(cur, report, weekly[text_day], datetime.fromisoformat(text_day), zone)

    def save_report(self, user, name, data, parsed):
        owner, zone = user["id"], ZoneInfo(user["timezone"])
        digest = sha256(data).digest()
        with self.upload_transaction() as (cur, created):
            # Serialize this account's imports so a retry never creates a second PDF.
            cur.execute('SELECT id FROM "user" WHERE id=%s FOR UPDATE', (owner,))
            cur.execute("SELECT id, source_timezone FROM report WHERE user_id=%s AND file_hash=%s FOR UPDATE", (owner, digest))
            row = cur.fetchone()
            if row:
                self.add_missing_weekly_glucose(cur, row["id"], ZoneInfo(row["source_timezone"]), parsed["days"])
                return row["id"]
            attachment = self.add_file(cur, created, owner, Upload("application/pdf", data))
            generated = parsed.get("generated")
            cur.execute("""INSERT INTO report (user_id,attachment_id,filename,file_hash,period_start,period_end,
                           generated_at,source_timezone,page_count) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (owner, attachment, name[:255], digest, parsed["start"], parsed["end"],
                         utc_time(generated, zone) if generated else None, zone.key, parsed["pages"]))
            report = cur.fetchone()["id"]
            for text_day, day in parsed["days"].items():
                midnight = datetime.fromisoformat(text_day)
                self.save_glucose_segments(cur, report, day, midnight, zone)
                event_page = day["page"] if day["source"] == "daily" else day.get("event_page")
                if event_page is None:
                    continue
                for minute, kind, amount, count in day["events"]:
                    stamp = midnight + timedelta(minutes=minute)
                    try:
                        at = utc_time(stamp.isoformat(), zone)
                    except ValueError:
                        continue
                    cur.execute("""INSERT INTO pump_event (report_id,page_number,occurred_at,event_type,initiated_by,
                                   amount,entry_count) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                                (report, event_page, at, "carb_entry" if kind == "carb" else "bolus",
                                 "user" if kind == "carb" else "unknown", amount, count))
        return report

    def meals(self, user, meal_id=None):
        owner, zone = user["id"], ZoneInfo(user["timezone"])
        with self.transaction() as cur:
            cur.execute("""SELECT m.*,a.id AS photo_id,a.captured_at FROM meal m
                           LEFT JOIN meal_photo p ON p.meal_id=m.id AND p.position=1
                           LEFT JOIN attachment a ON a.id=p.attachment_id
                           WHERE m.user_id=%s AND (%s::bigint IS NULL OR m.id=%s)""", (owner, meal_id, meal_id))
            return [{
                "id": str(row["id"]), "name": row["name"], "ingredients": row["ingredients"] or "",
                "at": local_time(row["eaten_at"], zone).isoformat(timespec="minutes"),
                "capturedAt": local_time(row["captured_at"], zone).isoformat() if row["captured_at"] else None,
                "updatedAt": int(row["updated_at"].replace(tzinfo=UTC).timestamp()*1000),
                "photo": f'/api/files/{row["photo_id"]}' if row["photo_id"] else None,
                **{key: float(row[f"{key}_g"]) if row[f"{key}_g"] is not None else None
                   for key in ("carbs","protein","fat")},
            } for row in cur.fetchall()]

    def save_meal(self, user, value):
        owner, zone = user["id"], ZoneInfo(user["timezone"])
        name = value["name"].strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("Enter a meal name.")
        at = utc_time(value["at"], zone)
        values = (name, at, value.get("ingredients", ""), *(value.get(key) for key in ("carbs","protein","fat")))
        meal_id = value.get("id")
        if meal_id is not None and (not isinstance(meal_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", meal_id)):
            raise ValueError("Invalid meal ID.")
        change_photo = "photo" in value or "photoUploadId" in value
        if change_photo:
            captured = value.get("capturedAt")
            captured = utc_time(captured, zone) if captured else None
            if "photoUploadId" in value:
                if "photo" in value:
                    raise ValueError("Choose one meal photo input.")
                photo = jpeg_upload(self.consume_upload(owner, value["photoUploadId"], "image/jpeg", 4 * 1024**2), captured)
            else:
                photo = photo_upload(value["photo"], captured)
        old_ids = []
        with self.upload_transaction() as (cur, created):
            if meal_id:
                cur.execute("SELECT id FROM meal WHERE user_id=%s AND id=%s FOR UPDATE", (owner, meal_id))
                if not cur.fetchone():
                    raise RequestError(404, "Meal not found.")
                cur.execute("""UPDATE meal SET name=%s,eaten_at=%s,ingredients=%s,carbs_g=%s,protein_g=%s,fat_g=%s
                               WHERE user_id=%s AND id=%s""", (*values, owner, meal_id))
            else:
                cur.execute("""INSERT INTO meal (user_id,name,eaten_at,ingredients,carbs_g,protein_g,fat_g)
                               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (owner, *values))
                meal_id = cur.fetchone()["id"]
            if change_photo:
                cur.execute("SELECT attachment_id FROM meal_photo WHERE meal_id=%s AND position=1", (meal_id,))
                row = cur.fetchone()
                if row:
                    old_ids.append(row["attachment_id"])
                cur.execute("DELETE FROM meal_photo WHERE meal_id=%s AND position=1", (meal_id,))
                if photo:
                    attachment = self.add_file(cur, created, owner, photo)
                    cur.execute("""INSERT INTO meal_photo (user_id,meal_id,attachment_id,position)
                                   VALUES (%s,%s,%s,1)""", (owner, meal_id, attachment))
        self.prune_files(owner, old_ids)
        return self.meals(user, meal_id)[0]

    def delete(self, owner, table, record):
        with self.transaction() as cur:
            if table == "report":
                cur.execute("SELECT attachment_id FROM report WHERE user_id=%s AND id=%s FOR UPDATE", (owner, record))
            else:
                cur.execute("""SELECT p.attachment_id FROM meal m LEFT JOIN meal_photo p ON p.meal_id=m.id
                               WHERE m.user_id=%s AND m.id=%s FOR UPDATE OF m""", (owner, record))
            files = [row["attachment_id"] for row in cur.fetchall() if row["attachment_id"] is not None]
            cur.execute(f"DELETE FROM {table} WHERE user_id=%s AND id=%s", (owner, record))
            if not cur.rowcount:
                raise RequestError(404, "Record not found.")
        self.prune_files(owner, files)

    def prune_files(self, owner, ids):
        for attachment in ids:
            with self.transaction() as cur:
                cur.execute("""SELECT storage_key FROM attachment WHERE id=%s AND user_id=%s
                               AND NOT EXISTS (SELECT 1 FROM report WHERE attachment_id=%s)
                               AND NOT EXISTS (SELECT 1 FROM meal_photo WHERE attachment_id=%s)
                               AND NOT EXISTS (SELECT 1 FROM message_attachment WHERE attachment_id=%s)
                               FOR UPDATE""", (attachment, owner, attachment, attachment, attachment))
                row = cur.fetchone()
                if row:
                    cur.execute("DELETE FROM attachment WHERE id=%s AND user_id=%s", (attachment, owner))
            if row:
                self.files.delete(row["storage_key"])

    def conversations(self, owner, conversation=None):
        with self.transaction() as cur:
            cur.execute("""SELECT c.id,(SELECT NULLIF(m.content,'') FROM message m WHERE m.conversation_id=c.id
                           ORDER BY m.position LIMIT 1) AS title FROM conversation c WHERE c.user_id=%s ORDER BY c.id DESC""",
                        (owner,))
            threads = [{"id": str(row["id"]), "title": (row["title"] or "")[:60]} for row in cur.fetchall()]
            target = conversation if conversation is not None else (threads[0]["id"] if threads else None)
            if target is not None and not any(thread["id"] == str(target) for thread in threads):
                raise RequestError(404, "Conversation not found.")
            messages = {}
            cur.execute("""SELECT m.id,m.role,m.content,p.attachment_id FROM message m
                           LEFT JOIN message_attachment p ON p.message_id=m.id
                           WHERE m.conversation_id=%s AND m.user_id=%s ORDER BY m.position,p.position""",
                        (target, owner))
            for row in cur.fetchall():
                message = messages.setdefault(row["id"], {"role": row["role"], "text": row["content"], "photos": []})
                if row["attachment_id"]:
                    message["photos"].append({"url": f'/api/files/{row["attachment_id"]}'})
        return {"id": str(target) if target is not None else None, "threads": threads, "messages": list(messages.values())}

    def new_conversation(self, owner):
        with self.transaction() as cur:
            cur.execute("INSERT INTO conversation (user_id) VALUES (%s) RETURNING id", (owner,))
            return str(cur.fetchone()["id"])

    def save_chat(self, owner, conversation, text, photos):
        with self.upload_transaction() as (cur, created):
            cur.execute("SELECT id FROM conversation WHERE user_id=%s AND id=%s FOR UPDATE", (owner, conversation))
            if not cur.fetchone():
                raise RequestError(404, "Conversation not found.")
            cur.execute("SELECT COALESCE(MAX(position),0) AS last FROM message WHERE conversation_id=%s", (conversation,))
            position = cur.fetchone()["last"] + 1
            sql = "INSERT INTO message (user_id,conversation_id,position,role,content) VALUES (%s,%s,%s,%s,%s) RETURNING id"
            cur.execute(sql, (owner, conversation, position, "user", text))
            message = cur.fetchone()["id"]
            for index, photo in enumerate(photos, 1):
                attachment = self.add_file(cur, created, owner, Upload("image/jpeg", photo))
                cur.execute("""INSERT INTO message_attachment (user_id,message_id,attachment_id,position)
                               VALUES (%s,%s,%s,%s)""", (owner, message, attachment, index))
            return position

    def save_reply(self, owner, conversation, position, reply):
        with self.transaction() as cur:
            cur.execute("""INSERT INTO message (user_id,conversation_id,position,role,content)
                           VALUES (%s,%s,%s,'assistant',%s)""", (owner, conversation, position + 1, reply))


def configured_store(*, require_object_storage=False):
    load_settings()
    options = connection_options(os.environ)
    bucket = os.environ.get("SWEETBOT_S3_BUCKET")
    if bucket:
        import boto3
        from botocore.config import Config

        endpoint = os.environ.get("SWEETBOT_S3_ENDPOINT")
        client = boto3.client(
            "s3", endpoint_url=endpoint,
            region_name=os.environ.get("SWEETBOT_S3_REGION") or ("auto" if endpoint else None),
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"),
        )
        return Store(options, files=S3Files(client, bucket))
    bucket = os.environ.get("SWEETBOT_SUPABASE_BUCKET")
    if bucket or require_object_storage:
        url = os.environ.get("SUPABASE_URL")
        secret = os.environ.get("SUPABASE_SECRET_KEY")
        if url and secret:
            return Store(options, files=SupabaseFiles(url, secret, bucket or "sweetbot-files"))
        raise ValueError("Set SUPABASE_URL and SUPABASE_SECRET_KEY to connect the private Supabase Storage bucket.")
    return Store(options, os.environ.get("SWEETBOT_FILE_DIRECTORY", ".data/files"))


def main():
    from psycopg import Error, connect

    parser = argparse.ArgumentParser(description="Create a SweetBot account")
    parser.add_argument("account")
    parser.add_argument("--timezone", default="Asia/Jerusalem")
    args = parser.parse_args()
    password = getpass("New password: ")
    if password != getpass("Confirm password: "):
        raise SystemExit("The passwords do not match.")
    try:
        store = configured_store()
        with connect(**store.options) as connection:
            migrate(connection)
        store.account(args.account, password, args.timezone)
    except (ValueError, RequestError, Error) as error:
        raise SystemExit(str(error)) from None
    print("Account created.")


if __name__ == "__main__":
    main()
