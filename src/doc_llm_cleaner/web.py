"""Локальный HTTP API и отдача web UI (только стандартная библиотека)."""

from __future__ import annotations

import json
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .bundle import decode_bundle_bytes
from .config import Config, load_config
from .models import AppError
from .service import (
    analyze_import,
    apply_import,
    build_units_payload,
    create_export,
    get_export_path,
    get_unit_detail,
)

STATIC_DIR = Path(__file__).parent / "static"
INDEX_FILE = STATIC_DIR / "index.html"
MAX_BODY_BYTES = 64 * 1024 * 1024


class App:
    def __init__(self, config_path: str | Path) -> None:
        self.config_path = Path(config_path)
        self._lock = threading.Lock()

    def config(self) -> Config:
        return load_config(self.config_path)

    def units_payload(self) -> dict:
        return build_units_payload(self.config())

    def unit_detail(self, unit_id: str) -> dict | None:
        return get_unit_detail(self.config(), unit_id)

    def export(self, unit_ids: list[str]) -> dict:
        with self._lock:
            return create_export(self.config(), unit_ids).to_dict()

    def export_text(self, export_id: str) -> str | None:
        path = get_export_path(self.config(), export_id)
        if path is None:
            return None
        return Path(path).read_text(encoding="utf-8")

    def analyze(self, bundle_text: str) -> dict:
        return analyze_import(self.config(), bundle_text).to_dict()

    def apply(self, bundle_text: str, accept_ids: list[str] | None) -> dict:
        with self._lock:
            return apply_import(self.config(), bundle_text, accept_ids).to_dict()


class Handler(BaseHTTPRequestHandler):
    server_version = "DocLLMCleaner/0.1"

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    @property
    def verbose(self) -> bool:
        return bool(getattr(self.server, "verbose", False))

    def log_message(self, fmt: str, *args) -> None:
        if self.verbose:
            super().log_message(fmt, *args)

    # -- helpers ----------------------------------------------------------

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, status: int, payload: object) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _read_body(self) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b""
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("некорректный Content-Length") from exc
        if length < 0:
            raise ValueError("некорректный Content-Length")
        if length > MAX_BODY_BYTES:
            raise ValueError("слишком большой запрос")
        data = self.rfile.read(length)
        return data

    # -- routing ----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._handle_get()
        except Exception as exc:  # pragma: no cover - защитная ветка
            self._handle_exception(exc)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._handle_post()
        except Exception as exc:  # pragma: no cover - защитная ветка
            self._handle_exception(exc)

    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, AppError):
            self._send_error_json(400, str(exc))
            return
        if isinstance(exc, (ValueError, json.JSONDecodeError)):
            self._send_error_json(400, str(exc))
            return
        if self.verbose:
            traceback.print_exc()
        try:
            self._send_error_json(500, f"внутренняя ошибка: {exc}")
        except Exception:
            pass

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            if not INDEX_FILE.is_file():
                self._send_error_json(500, "не найден index.html")
                return
            self._send_bytes(200, INDEX_FILE.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/api/units":
            self._send_json(200, self.app.units_payload())
            return
        if path.startswith("/api/units/"):
            unit_id = unquote(path[len("/api/units/") :])
            detail = self.app.unit_detail(unit_id)
            if detail is None:
                self._send_error_json(404, "юнит не найден")
                return
            self._send_json(200, detail)
            return
        if path.startswith("/api/exports/"):
            export_id = unquote(path[len("/api/exports/") :])
            text = self.app.export_text(export_id)
            if text is None:
                self._send_error_json(404, "экспорт не найден")
                return
            self._send_bytes(
                200,
                text.encode("utf-8"),
                "text/markdown; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="{export_id}.md"'},
            )
            return
        self._send_error_json(404, "не найдено")

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/exports":
            payload = json.loads(self._read_body().decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("ids"), list):
                raise ValueError("ожидался JSON вида {\"ids\": [...]}")
            ids = payload["ids"]
            if not all(isinstance(x, str) for x in ids):
                raise ValueError("ids должны быть строками")
            self._send_json(200, self.app.export(ids))
            return
        if path == "/api/imports/analyze":
            body = self._read_body()
            if not body:
                raise ValueError("пустой пакет")
            text = decode_bundle_bytes(body)
            self._send_json(200, self.app.analyze(text))
            return
        if path == "/api/imports/apply":
            payload = json.loads(self._read_body().decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("bundle"), str):
                raise ValueError("ожидался JSON вида {\"bundle\": \"...\", \"accept\": [...]}")
            accept = payload.get("accept")
            if accept is not None:
                if not isinstance(accept, list) or not all(isinstance(x, str) for x in accept):
                    raise ValueError("accept должен быть списком строк")
            self._send_json(200, self.app.apply(payload["bundle"], accept))
            return
        self._send_error_json(404, "не найдено")


class TextEditHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler, app: App, verbose: bool = False):
        super().__init__(server_address, handler)
        self.app = app
        self.verbose = verbose


def create_server(
    config_path: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    verbose: bool = False,
) -> TextEditHTTPServer:
    app = App(config_path)
    return TextEditHTTPServer((host, port), Handler, app, verbose=verbose)


def serve(
    config_path: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    open_browser: bool = False,
    verbose: bool = False,
) -> None:
    # валидируем конфиг до запуска сервера
    load_config(config_path)
    httpd = create_server(config_path, host=host, port=port, verbose=verbose)
    actual_port = httpd.server_address[1]
    display_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{display_host}:{actual_port}/"
    print(f"Web UI: {url}")
    print("Остановка: Ctrl+C")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
