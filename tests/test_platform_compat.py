import os
import subprocess
import sys

from storyvision.core.file_lock import lock_fd, unlock_fd
from storyvision.core.resources import host_resources


def test_lock_preserves_metadata_and_excludes_other_process(tmp_path):
    path = tmp_path / "共享 锁.lock"
    path.write_bytes(b'{"owner":"fixture"}\n')
    probe = """
import sys
from storyvision.core.file_lock import lock_fd, unlock_fd
with open(sys.argv[1], "r+b") as h:
    assert h.read().startswith(b'{')
    try:
        lock_fd(h.fileno(), blocking=False)
    except BlockingIOError:
        sys.exit(17)
    unlock_fd(h.fileno())
"""
    with path.open("r+b") as owner:
        owner.seek(2)
        lock_fd(owner.fileno(), blocking=False)
        assert owner.tell() == 2
        assert subprocess.run([sys.executable, "-c", probe, str(path)], timeout=15).returncode == 17
        unlock_fd(owner.fileno())
        assert owner.tell() == 2
    assert subprocess.run([sys.executable, "-c", probe, str(path)], timeout=15).returncode == 0
    assert path.read_bytes() == b'{"owner":"fixture"}\n'


def test_lock_released_by_process_exit(tmp_path):
    path = tmp_path / "release.lock"
    child = (
        "import os,sys; from storyvision.core.file_lock import lock_fd; "
        "f=open(sys.argv[1], 'a+b'); lock_fd(f.fileno()); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", child, str(path)], timeout=15, check=True)
    with path.open("r+b") as owner:
        lock_fd(owner.fileno(), blocking=False)
        unlock_fd(owner.fileno())


def test_physical_memory_inventory():
    data = host_resources()
    assert 0 <= data["ram_available_mib"] <= data["ram_total_mib"]
    assert data["ram_total_mib"] > 0
    if os.name == "nt":
        assert data["swap_total_mib"] is None
        assert data["pressure"] == {}


def test_unhandled_http_error_keeps_trace_server_side(caplog):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from storyvision.api.app import on_error

    app = FastAPI(exception_handlers={Exception: on_error})

    @app.get("/fixture")
    def fixture():
        raise RuntimeError("private fixture diagnostic")

    response = TestClient(app, raise_server_exceptions=False).get("/fixture")
    assert response.status_code == 500
    assert "private fixture diagnostic" not in response.text
    assert response.json()["request_id"] in caplog.text
    assert any(record.exc_info for record in caplog.records)



def test_legacy_app_redirect_preserves_query_and_workbench():
    from fastapi.testclient import TestClient
    from storyvision.api.app import app

    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/app?project=example", follow_redirects=False).headers["location"] == "/studio?project=example"
    assert client.get("/app/materials?p=x", follow_redirects=False).headers["location"] == "/materials?p=x"
