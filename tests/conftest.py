from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A fully isolated Service: no shared ~/.hermes state and no network calls at init."""
    home = tmp_path / "desk-home"
    runtime = tmp_path / "empty-hermes-runtime"
    runtime.mkdir()
    monkeypatch.setenv("AGENT_DESK_HOME", str(home))
    monkeypatch.setenv("AGENT_DESK_HERMES_RUNTIME_HOME", str(runtime))
    from agent_desk.service import Service

    service = Service()
    yield service
    try:
        service.stop_gateways()
    except Exception:
        pass
