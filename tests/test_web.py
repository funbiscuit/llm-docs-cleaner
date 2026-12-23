from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from conftest import Workspace, replace_unit_text, unit_by_anchor
from doc_llm_cleaner.web import create_server


class HttpClient:
    def __init__(self, base: str) -> None:
        self.base = base

    def get(self, path: str) -> tuple[int, bytes, dict]:
        req = urllib.request.Request(self.base + path, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers)

    def post(self, path: str, body: bytes | str, content_type: str) -> tuple[int, bytes, dict]:
        data = body.encode("utf-8") if isinstance(body, str) else body
        req = urllib.request.Request(
            self.base + path, data=data, method="POST", headers={"Content-Type": content_type}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers)

    def get_json(self, path: str) -> tuple[int, dict]:
        status, body, _ = self.get(path)
        return status, json.loads(body.decode("utf-8"))

    def post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        status, body, _ = self.post(path, json.dumps(payload), "application/json")
        return status, json.loads(body.decode("utf-8"))


@pytest.fixture
def server(sample_ws: Workspace):
    httpd = create_server(sample_ws.root / "textedit.toml", host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield HttpClient(f"http://127.0.0.1:{port}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_index_served(server: HttpClient):
    status, body, headers = server.get("/")
    assert status == 200
    text = body.decode("utf-8")
    assert "doc-llm-cleaner" in text
    assert "Экспортировать выбранное" in text
    assert "Импорт ответа LLM" in text
    assert headers["Content-Type"].startswith("text/html")
    # кириллица не превратилась в \u-escape в статике
    assert "Скачать" in text
    # деревья показывают только папки и файлы; чанки выбираются в предпросмотре
    assert 'id="units-tree"' in text
    assert "import-tree" in text
    assert "import-tree-pane" in text
    assert "markdown-body" in text
    assert "renderMarkdown" in text
    assert "renderDiffChunks" in text
    assert "renderMainFile" in text
    assert "renderImportFile" in text
    assert "renderMainUnitCard" in text
    assert "renderImportUnitBlock" in text
    assert "renderMainFileBlock" in text
    assert "renderImportFileBlock" in text
    assert "expandSingleChildChain" in text
    assert "main-resizer" in text
    assert "import-resizer" in text
    assert "setupResizer" in text
    assert "preview-file-block" in text
    assert "file-selected-info" in text
    assert "collapse-toggle" in text
    assert "preview-collapse-files-btn" in text
    assert "preview-collapse-chunks-btn" in text
    assert "import-preview-collapse-files-btn" in text
    assert "import-preview-collapse-chunks-btn" in text
    assert "direct-file-content" in text
    assert "formatFileSelection" in text
    assert "diffStatsFromUnit" in text
    assert "import-diff-stats" in text
    assert "import-selection-summary" in text
    assert "mainUnitCharCount" in text
    assert "mdDiffNodeChildren" in text
    assert "md-diff-unified" in text
    assert "md-diff-block-del" in text
    assert "md-diff-add-inline" in text
    assert 'id="filters-btn"' in text
    assert 'id="filters-popover"' in text
    assert 'data-add-filter="status"' in text
    assert 'data-add-filter="kind"' in text
    assert 'data-add-filter="commit"' in text
    assert "renderFilters" in text
    assert "FILTER_TYPES" in text
    assert "truncateSubject" in text
    assert "changed_unit_ids" in text
    assert "filter-card" in text
    assert "kind-filter" not in text
    assert "status-filter" not in text
    assert "renderUnitRow(" not in text
    assert "renderImportUnitRow(" not in text
    assert "Превью" in text and "Исходник" in text


def test_units_api_and_detail(server: HttpClient, sample_ws: Workspace):
    status, payload = server.get_json("/api/units")
    assert status == 200
    assert payload["root"] == str(sample_ws.root.resolve())
    assert len(payload["units"]) == 5
    readme = unit_by_anchor(payload, "README.md", "")
    assert readme["text"] == "# Проект\n\nПривет мир"
    assert payload["git"]["is_repo"] is False

    status, detail = server.get_json(f"/api/units/{readme['id']}")
    assert status == 200
    assert detail["id"] == readme["id"]
    assert detail["text"] == readme["text"]

    status, err = server.get_json("/api/units/000000000000")
    assert status == 404
    assert "error" in err


def test_export_download_analyze_apply_flow(server: HttpClient, sample_ws: Workspace):
    status, payload = server.get_json("/api/units")
    readme = unit_by_anchor(payload, "README.md", "")
    guide = unit_by_anchor(payload, "docs/guide.md", "")

    status, exp = server.post_json("/api/exports", {"ids": [readme["id"], guide["id"]]})
    assert status == 200
    assert exp["export_id"].startswith("E-")
    assert exp["download_url"] == f"/api/exports/{exp['export_id']}"
    assert exp["unit_ids"] == [readme["id"], guide["id"]]

    status, body, headers = server.get(exp["download_url"])
    assert status == 200
    assert "attachment" in headers.get("Content-Disposition", "")
    bundle = body.decode("utf-8")
    assert "<<<MT-BUNDLE " in bundle

    edited = replace_unit_text(bundle, readme["id"], "# Проект\n\nОбновлено через web")
    status, body, _ = server.post("/api/imports/analyze", edited, "text/markdown; charset=utf-8")
    assert status == 200
    analysis = json.loads(body.decode("utf-8"))
    by_id = {u["id"]: u for u in analysis["units"]}
    assert by_id[readme["id"]]["status"] == "changed"
    assert by_id[guide["id"]]["status"] == "unchanged"
    assert analysis["counts"]["changed"] == 1
    chunks = by_id[readme["id"]]["diff_chunks"]
    assert chunks
    added = [line for chunk in chunks for line in chunk["lines"] if line["kind"] == "add"]
    assert any("Обновлено через web" in line["text"] for line in added)

    status, report = server.post_json(
        "/api/imports/apply", {"bundle": edited, "accept": [readme["id"]]}
    )
    assert status == 200
    assert [a["id"] for a in report["applied"]] == [readme["id"]]
    assert report["errors"] == []
    assert sample_ws.read("README.md") == "# Проект\n\nОбновлено через web\n"

    status, payload2 = server.get_json("/api/units")
    readme2 = [u for u in payload2["units"] if u["id"] == readme["id"]][0]
    assert readme2["status"] == "edited"
    assert readme2["history"] and readme2["history"][0]["export_id"] == exp["export_id"]


def test_api_errors(server: HttpClient):
    status, err = server.post_json("/api/exports", {"ids": []})
    assert status == 400
    assert "не выбрано" in err["error"]

    status, body, _ = server.post("/api/exports", "{сломано", "application/json")
    assert status == 400
    assert "error" in json.loads(body.decode("utf-8"))

    status, err = server.post_json("/api/exports", {"ids": ["000000000000"]})
    assert status == 400
    assert "неизвестные id" in err["error"]

    status, err = server.post_json("/api/imports/apply", {"bundle": 123})
    assert status == 400

    status, body, _ = server.post("/api/imports/analyze", b"", "text/markdown")
    assert status == 400

    status, err = server.get_json("/api/exports/../../etc/passwd")
    assert status == 404

    status, err = server.get_json("/api/nope")
    assert status == 404


def test_analysis_endpoint_reports_parse_errors(server: HttpClient):
    bad = '<<<MT-UNIT {"id":"aaaaaaaaaaaa","kind":"markdown","file":"a.md","anchor":""}>>>\nбез конца\n'
    status, body, _ = server.post("/api/imports/analyze", bad, "text/markdown; charset=utf-8")
    assert status == 200
    data = json.loads(body.decode("utf-8"))
    assert data["units"] == []
    assert data["errors"]
