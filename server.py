"""Run SweetBot's local web app and PDF parser."""

import argparse
import base64
import json
from http.cookies import CookieError, SimpleCookie
from functools import lru_cache
import logging
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from uuid import uuid4
from urllib.parse import unquote, urlsplit

from carelink import parse_report
from database import load_settings
from meal_agent import AgentError, chat_reply, estimate_photo
from persistence import JPEG, RequestError, SESSION_SECONDS, configured_store


STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/i18n.js": ("i18n.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/agent.js": ("agent.js", "text/javascript"),
    "/chat.js": ("chat.js", "text/javascript"),
    "/session.js": ("session.js", "text/javascript"),
}
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_MEAL_PHOTOS = 5
MAX_ENCODED_PHOTOS_BYTES = 4 * ((MAX_PHOTO_BYTES + 2) // 3) * MAX_MEAL_PHOTOS
MAX_ESTIMATE_BYTES = MAX_ENCODED_PHOTOS_BYTES + 1024
MAX_CHAT_BYTES = MAX_ENCODED_PHOTOS_BYTES + 320 * 1024
IMPORT_SLOT = BoundedSemaphore()
PHOTO_SLOT = BoundedSemaphore()
LOGIN_SLOT = BoundedSemaphore(2)
LOGGER = logging.getLogger("sweetbot.meal_agent")
HTTP_LOGGER = logging.getLogger("sweetbot.http")
API_ROUTES = {"/api/login", "/api/register", "/api/import", "/api/agent/status", "/api/agent/estimate", "/api/agent/chat"}


def public_origin(value):
    if not value:
        return None
    try:
        url = urlsplit(value)
        port = url.port
        if (url.scheme != "https"
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", url.hostname or "")
                or port == 0
                or url.netloc.lower() != url.hostname + (f":{port}" if port is not None else "")
                or url.path not in ("", "/")
                or any(character.isspace() or character in "?#" for character in value)):
            raise ValueError
    except ValueError:
        raise ValueError("Set the public URL to an HTTPS origin such as https://sweetbot.example.com.") from None
    return f"https://{url.hostname}" + (f":{port}" if port not in (None, 443) else "")


def matches_origin(host, origin):
    authority = origin.removeprefix("https://")
    return host == authority or (":" not in authority and host == authority + ":443")


def storage_origin():
    if os.environ.get("SWEETBOT_S3_BUCKET"):
        region = os.environ.get("SWEETBOT_S3_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        endpoint = os.environ.get("SWEETBOT_S3_ENDPOINT") or (
            f"https://s3.{region}.amazonaws.com" if region else "https://s3.amazonaws.com"
        )
    else:
        endpoint = os.environ.get("SUPABASE_URL")
    try:
        return public_origin(endpoint)
    except ValueError:
        return None


def load_local_api_key(path=STATIC.parent / ".env"):
    if os.environ.get("OPENAI_API_KEY"):
        return
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        name, separator, value = line.partition("=")
        if not separator or name.strip() != "OPENAI_API_KEY":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1].strip()
        if value:
            os.environ["OPENAI_API_KEY"] = value
        return


class SweetBotHandler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        path = self.path.split("?", 1)[0]
        route = path if path in FILES or path in API_ROUTES else "(unknown route)"
        HTTP_LOGGER.info("%s %s → HTTP %s", self.command, route, code)

    def send_body(self, status, mime, data, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("X-Content-Type-Options", "nosniff")
        upload_origin = storage_origin()
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; connect-src 'self'"
                         + (f" {upload_origin}" if upload_origin else ""))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, data, cookie=None):
        self.send_body(status, "application/json", json.dumps(data, ensure_ascii=False).encode(), cookie)

    def request_origin(self):
        host = self.headers.get("Host", "").lower()
        origin = getattr(self.server, "public_origin", None)
        # The reverse proxy terminates TLS and preserves Host. The backend stays private.
        if origin and matches_origin(host, origin):
            return origin
        port = self.server.server_port
        if host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return f"http://{host}"
        return None

    def get_store(self):
        return getattr(self.server, "store", None)

    def session_cookie(self, token, seconds):
        secure = "; Secure" if self.request_origin().startswith("https:") else ""
        return f"sweetbot_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={seconds}{secure}"

    def session_token(self):
        try:
            value = SimpleCookie(self.headers.get("Cookie", "")).get("sweetbot_session")
            return value.value if value else None
        except CookieError:
            return None

    def read_json(self, limit):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
            raise RequestError(400, "The request could not be read.")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError
        return data

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        origin = self.request_origin()
        route = urlsplit(self.path).path
        if origin is None:
            self.send_error(404)
            return
        if method == "GET" and route in FILES:
            filename, mime = FILES[route]
            self.send_body(200, f"{mime}; charset=utf-8", (STATIC / filename).read_bytes())
            return
        if not route.startswith("/api/"):
            self.send_error(404)
            return
        if method != "GET" and self.headers.get("Origin") != origin:
            self.send_json(403, {"error": "Open SweetBot to use this feature."})
            return
        try:
            self.handle_api(method, route)
        except RequestError as error:
            self.send_json(error.status, {"error": str(error)})
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            self.send_json(400, {"error": "The request could not be read."})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            HTTP_LOGGER.error("Storage request failed: %s", type(error).__name__)
            self.send_json(503, {"error": "SweetBot server storage is unavailable."})

    def handle_api(self, method, route):
        store = self.get_store()
        if store is None:
            raise RequestError(503, "Configure SweetBot server storage before signing in.")
        token = self.session_token()
        if method == "POST" and route in ("/api/login", "/api/register"):
            details = self.read_json(4096)
            if not LOGIN_SLOT.acquire(blocking=False):
                raise RequestError(429, "Please wait and try signing in again.")
            try:
                if route == "/api/register":
                    token = store.account(details.get("account"), details.get("password"), details.get("timezone"),
                                          language=details.get("language", "en"), start_session=True)
                    status = 201
                else:
                    token = store.login(details["account"], details["password"])
                    status = 200
            finally:
                LOGIN_SLOT.release()
            self.send_json(status, {}, self.session_cookie(token, SESSION_SECONDS))
            return
        user = store.user(token)
        if not user:
            raise RequestError(401, "Sign in to SweetBot.")
        owner = user["id"]
        record = re.fullmatch(r"/api/(reports|meals|files|conversations)/([1-9][0-9]{0,18})", route)
        if (method, route) == ("GET", "/api/session"):
            self.send_json(200, {"name": user["name"], "language": user["language"], "timezone": user["timezone"],
                                 "directUploads": store.direct_uploads})
        elif (method, route) == ("POST", "/api/uploads"):
            upload = self.read_json(1024)
            mime = upload.get("type")
            size = upload.get("size")
            limits = {"application/pdf": MAX_PDF_BYTES, "image/jpeg": MAX_PHOTO_BYTES}
            if not isinstance(mime, str) or type(size) is not int or not 0 < size <= limits.get(mime, 0):
                raise RequestError(400, "Choose a PDF under 20 MB or a JPEG photo under 4 MB.")
            self.send_json(201, store.stage_upload(owner, mime, size))
        elif (method, route) == ("POST", "/api/logout"):
            store.logout(token)
            self.send_json(200, {}, self.session_cookie("", 0))
        elif (method, route) == ("POST", "/api/language"):
            language = self.read_json(1024)["language"]
            if language not in ("en", "he"):
                raise ValueError
            with store.transaction() as cur:
                cur.execute('UPDATE "user" SET language=%s WHERE id=%s', (language, owner))
            self.send_json(200, {})
        elif method == "GET" and route == "/api/agent/status":
            self.send_json(200, {"configured": bool(os.environ.get("OPENAI_API_KEY"))})
        elif method == "POST" and route in ("/api/agent/estimate", "/api/agent/chat"):
            self.respond_to_agent(int(self.headers.get("Content-Length", "0")), user)
        elif (method, route) == ("GET", "/api/reports"):
            self.send_json(200, store.reports(user))
        elif (method, route) == ("POST", "/api/import"):
            self.import_report(store, user)
        elif (method, route) == ("GET", "/api/meals"):
            self.send_json(200, store.meals(user))
        elif (method, route) == ("POST", "/api/meals"):
            self.send_json(200, store.save_meal(user, self.read_json(6 * 1024**2)))
        elif route == "/api/profile" and method in ("GET", "POST"):
            values = self.read_json(16384) if method == "POST" else None
            self.send_json(200, store.profile(owner, values))
        elif method == "DELETE" and record and record[1] in ("reports", "meals"):
            store.delete(owner, {"reports": "report", "meals": "meal"}[record[1]], int(record[2]))
            self.send_json(200, {})
        elif method == "GET" and record and record[1] == "files":
            mime, data = store.file(owner, int(record[2]), redirect_pdf=True)
            if isinstance(data, str):
                self.send_response(302)
                self.send_header("Location", data)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_body(200, mime, data)
        elif method == "GET" and (route == "/api/conversations" or record and record[1] == "conversations"):
            self.send_json(200, store.conversations(owner, record[2] if record else None))
        elif (method, route) == ("POST", "/api/conversations"):
            self.send_json(201, store.conversations(owner, store.new_conversation(owner)))
        else:
            raise RequestError(404, "Page not found.")

    def import_report(self, store, user):
        size = int(self.headers.get("Content-Length", "0"))
        content_type = self.headers.get_content_type()
        if content_type not in ("application/pdf", "application/json") or not 0 < size <= MAX_PDF_BYTES:
            raise RequestError(400, "Choose a PDF under 20 MB.")
        if not IMPORT_SLOT.acquire(blocking=False):
            raise RequestError(409, "Another PDF is being imported. Try again when it finishes.")
        try:
            if content_type == "application/json":
                upload = self.read_json(4096)
                data = store.consume_upload(user["id"], upload.get("uploadId"), "application/pdf", MAX_PDF_BYTES)
                name = upload.get("filename") or "CareLink.pdf"
                if not isinstance(name, str):
                    raise ValueError
            else:
                data = self.rfile.read(size)
                name = unquote(self.headers.get("X-SweetBot-Filename", "")) or "CareLink.pdf"
            if not data.startswith(b"%PDF-"):
                raise RequestError(422, "This file does not have a PDF header.")
            try:
                parsed = parse_report(data)
            except Exception:
                raise RequestError(422, "SweetBot could not read this PDF. Use an unlocked report exported from CareLink.") from None
            report = store.save_report(user, name, data, parsed)
            self.send_json(200, store.reports(user, report)[0])
        finally:
            IMPORT_SLOT.release()

    def decode_photos(self, images):
        if not isinstance(images, list) or len(images) > MAX_MEAL_PHOTOS:
            raise ValueError
        photos = [base64.b64decode(image, validate=True) for image in images]
        if not all(photo.startswith(JPEG) and len(photo) <= MAX_PHOTO_BYTES for photo in photos):
            raise ValueError
        return photos

    def request_photos(self, message, owner):
        if "uploadIds" in message:
            ids = message["uploadIds"]
            if ("images" in message or "image" in message or not isinstance(ids, list)
                    or not 1 <= len(ids) <= MAX_MEAL_PHOTOS
                    or not all(isinstance(item, str) for item in ids) or len(ids) != len(set(ids))):
                raise ValueError
            store = self.get_store()
            photos = [store.consume_upload(owner, item, "image/jpeg", MAX_PHOTO_BYTES) for item in ids]
            if not all(photo.startswith(JPEG) for photo in photos):
                raise ValueError
            return photos
        legacy_image = message.get("image")
        return self.decode_photos(message.get("images", [legacy_image] if legacy_image else []))

    def read_chat(self, data, owner):
        try:
            message = json.loads(data)
            text = message.get("text", "").strip()
            photos = self.request_photos(message, owner)
            if len(text) > 2000 or not (text or photos):
                raise ValueError
            conversation = message.get("conversation")
            if conversation is not None and (not isinstance(conversation, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", conversation)):
                raise ValueError
            return text, photos, conversation
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            raise AgentError(400, "Write a message or attach up to 5 photos under 4 MB each.", reason="invalid_chat") from None

    def read_estimate_photos(self, data, content_type, owner):
        try:
            if content_type == "image/jpeg":
                photos = [data]
            else:
                photos = self.request_photos(json.loads(data), owner)
            if not photos or not all(photo.startswith(JPEG) and len(photo) <= MAX_PHOTO_BYTES for photo in photos):
                raise ValueError
            return photos
        except (KeyError, TypeError, ValueError, RecursionError):
            raise AgentError(400, "Choose 1 to 5 photos that SweetBot can convert to JPEG under 4 MB each.",
                             reason="invalid_photo") from None

    def respond_to_agent(self, size, user):
        chat = self.path == "/api/agent/chat"
        action = "Chat" if chat else "Estimate"
        saved_conversation = None
        request_id = uuid4().hex[:12]
        started = monotonic()
        LOGGER.info("[%s] %s request received.", request_id, action)
        try:
            content_type = self.headers.get_content_type()
            if chat and (content_type != "application/json" or not 0 < size <= MAX_CHAT_BYTES):
                raise AgentError(400, "Write a message or attach up to 5 photos under 4 MB each.", reason="invalid_chat")
            if not chat:
                estimate_limits = {"image/jpeg": MAX_PHOTO_BYTES, "application/json": MAX_ESTIMATE_BYTES}
                if not 0 < size <= estimate_limits.get(content_type, 0):
                    raise AgentError(400, "Choose 1 to 5 photos that SweetBot can convert to JPEG under 4 MB each.",
                                     reason="invalid_photo")
            if not PHOTO_SLOT.acquire(blocking=False):
                raise AgentError(409, "SweetBot is processing another AI request. Try again shortly.", reason="busy")
            try:
                data = self.rfile.read(size)
                LOGGER.info("[%s] Request received in full. Starting provider request.", request_id)
                language = "he" if self.headers.get("X-SweetBot-Language") == "he" else "en"
                if chat:
                    text, photos, conversation = self.read_chat(data, user["id"])
                    store = self.get_store()
                    owner = user["id"]
                    conversation = conversation or store.new_conversation(owner)
                    previous = store.conversations(owner, conversation)["messages"]
                    history = [{"role": turn["role"], "content": turn["text"] or "[Food photos shared]"}
                               for turn in previous[-12:]]
                    position = store.save_chat(owner, conversation, text, photos)
                    saved_conversation = conversation
                    result = chat_reply(text, history, photos, language=language)
                    store.save_reply(owner, conversation, position, result["reply"])
                else:
                    result = estimate_photo(self.read_estimate_photos(data, content_type, user["id"]), language=language)
            finally:
                PHOTO_SLOT.release()
        except (AgentError, RequestError) as error:
            status = error.status
            provider_status = getattr(error, "provider_status", None)
            reason = getattr(error, "reason", "request_error")
            result = {"error": str(error), "reason": reason, "providerStatus": provider_status}
            LOGGER.warning("[%s] %s failed after %.1fs. HTTP %s, provider HTTP %s, %s.",
                           request_id, action, monotonic() - started, status, provider_status or "n/a", reason)
        except Exception as error:
            status = 500
            result = {"error": "SweetBot stopped while processing this request.", "reason": "internal_error"}
            LOGGER.error("[%s] %s failed after %.1fs: %s.", request_id, action, monotonic() - started, type(error).__name__)
        else:
            status = 200
            LOGGER.info("[%s] %s response received after %.1fs.", request_id, action, monotonic() - started)
        if saved_conversation is not None:
            result["conversation"] = saved_conversation
        try:
            self.send_json(status, {"requestId": request_id, **result})
        except (BrokenPipeError, ConnectionResetError):
            LOGGER.info("[%s] Browser disconnected before receiving the result.", request_id)


@lru_cache(maxsize=1)
def function_store():
    try:
        return configured_store(require_object_storage=True)
    except ValueError as error:
        raise RequestError(503, str(error)) from None


class handler(SweetBotHandler):
    """Vercel's Python function entrypoint."""

    def request_origin(self):
        host = self.headers.get("Host", "").lower()
        candidates = [os.environ.get("SWEETBOT_PUBLIC_URL")]
        if deployment := os.environ.get("VERCEL_URL"):
            candidates.append("https://" + deployment)
        if os.environ.get("VERCEL_ENV") == "production":
            if production := os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
                candidates.append("https://" + production)
        for value in candidates:
            origin = public_origin(value)
            if origin and matches_origin(host, origin):
                return origin
        return None

    def get_store(self):
        return function_store()


def main():
    load_settings()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--bind", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1",
                     help="Listen on loopback by default, or on container interfaces")
    cli.add_argument("--public-url", default=os.environ.get("SWEETBOT_PUBLIC_URL"),
                     help="Public HTTPS origin served by the reverse proxy (or set SWEETBOT_PUBLIC_URL)")
    options = cli.parse_args()
    try:
        origin = public_origin(options.public_url)
    except ValueError as error:
        cli.error(str(error))
    load_local_api_key()
    log_format = "%(asctime)s %(levelname)s %(name)s %(message)s"
    logging.basicConfig(level=logging.INFO, format=log_format)
    log_dir = Path(os.environ.get("SWEETBOT_LOG_DIRECTORY", STATIC.parent / ".logs"))
    log_path = log_dir / "sweetbot.log"
    try:
        log_dir.mkdir(mode=0o700, exist_ok=True)
        disk_log = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    except OSError:
        logging.getLogger("sweetbot").warning("File logging is unavailable. Logging to the terminal.")
    else:
        disk_log.setFormatter(logging.Formatter(log_format))
        logging.getLogger().addHandler(disk_log)
    with ThreadingHTTPServer((options.bind, options.port), SweetBotHandler) as server:
        server.public_origin = origin
        try:
            server.store = configured_store()
        except ValueError:
            server.store = None
            logging.getLogger("sweetbot").warning("Configure PostgreSQL storage before using SweetBot.")
        print(f"SweetBot is ready at http://127.0.0.1:{server.server_port}", flush=True)
        logging.getLogger("sweetbot").info("SweetBot is listening on port %d.", server.server_port)
        if origin:
            print(f"Public origin configured: {origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
