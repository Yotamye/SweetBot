"""Run SweetBot's local web app and PDF parser."""

import argparse
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from uuid import uuid4

from carelink import parse_report
from meal_agent import AgentError, estimate_photo


STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/i18n.js": ("i18n.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/agent.js": ("agent.js", "text/javascript"),
}
MAX_PDF_BYTES = 20 * 1024 * 1024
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

    def valid_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_GET(self):
        if not self.valid_host():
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
        if not self.valid_host() or self.path not in {"/api/import", "/api/agent/estimate"}:
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers['Host']}":
            self.send_json(403, {"error": "Import from the SweetBot page."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if self.path == "/api/agent/estimate":
            self.analyze_photo(size)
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

    def analyze_photo(self, size):
        request_id = uuid4().hex[:12]
        started = monotonic()
        LOGGER.info("[%s] Estimate request received.", request_id)
        try:
            if self.headers.get_content_type() != "image/jpeg" or not 0 < size <= 4 * 1024 * 1024:
                raise AgentError(400, "Choose a photo that SweetBot can convert to a JPEG under 4 MB.", reason="invalid_photo")
            if not PHOTO_SLOT.acquire(blocking=False):
                raise AgentError(409, "Another photo estimate is running. Try again when it finishes.", reason="busy")
            try:
                photo = self.rfile.read(size)
                LOGGER.info("[%s] Photo received. Starting provider request.", request_id)
                language = "he" if self.headers.get("X-SweetBot-Language") == "he" else "en"
                result = estimate_photo(photo, language=language)
            finally:
                PHOTO_SLOT.release()
        except AgentError as error:
            status = error.status
            result = {"error": str(error), "reason": error.reason, "providerStatus": error.provider_status}
            LOGGER.warning("[%s] Estimate failed after %.1fs. HTTP %s, provider HTTP %s, %s.",
                           request_id, monotonic() - started, status, error.provider_status or "n/a", error.reason)
        except Exception as error:
            status = 500
            result = {"error": "SweetBot stopped while processing the estimate.", "reason": "internal_error"}
            LOGGER.error("[%s] Estimate failed after %.1fs: %s.", request_id, monotonic() - started, type(error).__name__)
        else:
            status = 200
            LOGGER.info("[%s] Estimate received after %.1fs.", request_id, monotonic() - started)
        try:
            self.send_json(status, {"requestId": request_id, **result})
        except (BrokenPipeError, ConnectionResetError):
            LOGGER.info("[%s] Browser disconnected before receiving the result.", request_id)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8765)
    options = cli.parse_args()
    load_local_api_key()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with ThreadingHTTPServer(("127.0.0.1", options.port), SweetBotHandler) as server:
        print(f"SweetBot is ready at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
