"""Run SweetBot's local web app and PDF parser."""

import argparse
import base64
import json
import logging
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from uuid import uuid4

from carelink import parse_report
from meal_agent import AgentError, chat_reply, estimate_photo


STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/i18n.js": ("i18n.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/agent.js": ("agent.js", "text/javascript"),
    "/chat.js": ("chat.js", "text/javascript"),
}
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_CHAT_BYTES = 6 * 1024 * 1024
IMPORT_SLOT = BoundedSemaphore()
PHOTO_SLOT = BoundedSemaphore()
LOGGER = logging.getLogger("sweetbot.meal_agent")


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
    def send_body(self, status, mime, data):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, data):
        self.send_body(status, "application/json", json.dumps(data, ensure_ascii=False).encode())

    def request_origin(self):
        host = self.headers.get("Host", "").lower()
        port = self.server.server_port
        if self.headers.get("Tailscale-Funnel-Request"):
            return None
        if self.headers.get("X-Forwarded-Host") is None and host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return f"http://{host}"
        # Serve replaces these headers. The local listener is never exposed directly to the network.
        phone_host = getattr(self.server, "phone_host", None)
        phone_user = getattr(self.server, "phone_user", None)
        if (phone_host and phone_user and host == phone_host
                and self.headers.get("X-Forwarded-Host", "").lower() == phone_host
                and self.headers.get("X-Forwarded-Proto") == "https"
                and self.headers.get("Tailscale-User-Login", "").casefold() == phone_user):
            return f"https://{host}"
        return None

    def do_GET(self):
        if self.request_origin() is None:
            self.send_error(404)
            return
        if self.path == "/api/agent/status":
            self.send_json(200, {"configured": bool(os.environ.get("OPENAI_API_KEY"))})
            return
        if self.path not in FILES:
            self.send_error(404)
            return
        filename, mime = FILES[self.path]
        self.send_body(200, f"{mime}; charset=utf-8", (STATIC / filename).read_bytes())

    def do_POST(self):
        request_origin = self.request_origin()
        if request_origin is None or self.path not in {"/api/import", "/api/agent/estimate", "/api/agent/chat"}:
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != request_origin:
            self.send_json(403, {"error": "Import from the SweetBot page."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if self.path in {"/api/agent/estimate", "/api/agent/chat"}:
            self.respond_to_agent(size)
            return
        if self.headers.get_content_type() != "application/pdf" or not 0 < size <= MAX_PDF_BYTES:
            self.send_json(400, {"error": "Choose a PDF under 20 MB."})
            return
        if not IMPORT_SLOT.acquire(blocking=False):
            self.send_json(409, {"error": "Another PDF is being imported. Try again when it finishes."})
            return
        try:
            data = self.rfile.read(size)
            if not data.startswith(b"%PDF-"):
                raise ValueError("This file does not have a PDF header.")
            report = parse_report(data)
        except ValueError as error:
            self.send_json(422, {"error": str(error)})
        except Exception:
            self.send_json(422, {"error": "SweetBot could not read this PDF. Use an unlocked report exported from CareLink."})
        else:
            self.send_json(200, report)
        finally:
            IMPORT_SLOT.release()

    def read_chat(self, data):
        try:
            message = json.loads(data)
            text = message.get("text", "").strip()
            history = message.get("history", [])
            image = message.get("image")
            if len(text) > 2000 or not (text or image) or not isinstance(history, list) or len(history) > 12:
                raise ValueError
            turns = []
            for turn in history:
                role, content = turn["role"], turn["content"]
                if role not in ("user", "assistant") or not isinstance(content, str) or not 0 < len(content) <= 3600:
                    raise ValueError
                turns.append({"role": role, "content": content})
            photo = base64.b64decode(image, validate=True) if image else None
            if image and not 0 < len(photo) <= MAX_PHOTO_BYTES:
                raise ValueError
            return text, turns, photo
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AgentError(400, "Choose a photo or write a message that SweetBot can send.", reason="invalid_chat") from None

    def respond_to_agent(self, size):
        chat = self.path == "/api/agent/chat"
        action = "Chat" if chat else "Estimate"
        request_id = uuid4().hex[:12]
        started = monotonic()
        LOGGER.info("[%s] %s request received.", request_id, action)
        try:
            content_type = self.headers.get_content_type()
            if chat and (content_type != "application/json" or not 0 < size <= MAX_CHAT_BYTES):
                raise AgentError(400, "Choose a photo or write a message that SweetBot can send.", reason="invalid_chat")
            if not chat and (content_type != "image/jpeg" or not 0 < size <= MAX_PHOTO_BYTES):
                raise AgentError(400, "Choose a photo that SweetBot can convert to a JPEG under 4 MB.", reason="invalid_photo")
            if not PHOTO_SLOT.acquire(blocking=False):
                raise AgentError(409, "SweetBot is processing another AI request. Try again shortly.", reason="busy")
            try:
                data = self.rfile.read(size)
                LOGGER.info("[%s] Request received in full. Starting provider request.", request_id)
                language = "he" if self.headers.get("X-SweetBot-Language") == "he" else "en"
                if chat:
                    result = chat_reply(*self.read_chat(data), language=language)
                else:
                    result = estimate_photo(data, language=language)
            finally:
                PHOTO_SLOT.release()
        except AgentError as error:
            status = error.status
            result = {"error": str(error), "reason": error.reason, "providerStatus": error.provider_status}
            LOGGER.warning("[%s] %s failed after %.1fs. HTTP %s, provider HTTP %s, %s.",
                           request_id, action, monotonic() - started, status, error.provider_status or "n/a", error.reason)
        except Exception as error:
            status = 500
            result = {"error": "SweetBot stopped while processing this request.", "reason": "internal_error"}
            LOGGER.error("[%s] %s failed after %.1fs: %s.", request_id, action, monotonic() - started, type(error).__name__)
        else:
            status = 200
            LOGGER.info("[%s] %s response received after %.1fs.", request_id, action, monotonic() - started)
        try:
            self.send_json(status, {"requestId": request_id, **result})
        except (BrokenPipeError, ConnectionResetError):
            LOGGER.info("[%s] Browser disconnected before receiving the result.", request_id)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--phone-url", help="HTTPS URL printed by Tailscale Serve")
    cli.add_argument("--phone-user", help="Tailscale login allowed to access the phone URL")
    options = cli.parse_args()
    phone_host = None
    if options.phone_url is not None or options.phone_user is not None:
        match = re.fullmatch(r"https://([a-z0-9-]+\.[a-z0-9-]+\.ts\.net)/?", options.phone_url or "", re.IGNORECASE)
        if not match or not (options.phone_user or "").strip():
            cli.error("Pass both the HTTPS Tailscale Serve URL (--phone-url) and your Tailscale login (--phone-user).")
        phone_host = match[1].lower()
    load_local_api_key()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with ThreadingHTTPServer(("127.0.0.1", options.port), SweetBotHandler) as server:
        server.phone_host = phone_host
        server.phone_user = options.phone_user.strip().casefold() if phone_host else None
        print(f"SweetBot is ready at http://127.0.0.1:{server.server_port}", flush=True)
        if phone_host:
            print(f"Private iPhone URL: https://{phone_host}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
