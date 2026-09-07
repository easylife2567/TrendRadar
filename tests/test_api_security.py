from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from web_server.app import create_app
from web_server.settings import WebSettings


def make_client(monkeypatch, tmp_path):
    monkeypatch.setenv("TRENDRADAR_API_KEY", "test-key")
    settings = WebSettings(
        project_root=__import__("pathlib").Path(__file__).parents[1],
        output_root_override=tmp_path / "output",
        env="prod",
    )
    app = create_app(settings=settings)
    app.state.pipeline_runner.launch = lambda kind: SimpleNamespace(describe=lambda: f"unit={kind}")
    return TestClient(app), app


def test_all_unsafe_methods_require_key(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    with client:
        assert client.post("/api/pipeline/run").status_code == 401
        assert client.put("/api/nonexistent").status_code == 401
        assert client.patch("/api/nonexistent").status_code == 401
        assert client.delete("/api/nonexistent").status_code == 401


def test_pipeline_job_is_persisted_and_duplicate_is_conflict(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    with client:
        response = client.post("/api/pipeline/run", headers={"X-API-Key": "test-key"})
        assert response.status_code == 202
        task_id = response.json()["data"]["task_id"]
        state = client.get(f"/api/system/jobs/{task_id}").json()["data"]
        assert state["status"] == "queued"
        conflict = client.post("/api/pipeline/run", headers={"X-API-Key": "test-key"})
        assert conflict.status_code == 409


def test_security_headers_and_report_download(monkeypatch, tmp_path):
    report_dir = tmp_path / "output" / "html" / "2026-01-02"
    report_dir.mkdir(parents=True)
    (report_dir / "09-00.html").write_text("<h1>safe report</h1>", encoding="utf-8")
    client, _ = make_client(monkeypatch, tmp_path)
    with client:
        response = client.get("/api/reports/2026-01-02/html")
        assert response.status_code == 200
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        download = client.get("/api/reports/2026-01-02/download")
        assert download.status_code == 200
        assert "attachment" in download.headers["content-disposition"]


def test_traversal_and_unknown_routes_are_json(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    with client:
        invalid = client.get("/api/reports/..../html")
        assert invalid.status_code == 400
        missing = client.get("/api/does-not-exist")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "NOT_FOUND"
