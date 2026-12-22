"""A test build never follows a stored path out of its test folder."""

import json
from pathlib import Path

import pytest

from packing_tool import session_registry_manager as srm

LIVE = r"\\server\share\Sessions\CLIENT_M"


class _Profiles:
    def __init__(self, root):
        self.root = root

    def get_sessions_root(self):
        return self.root


@pytest.fixture
def copied_registry(tmp_path):
    """A registry copied from the live server, live paths and all."""
    client = tmp_path / "CLIENT_M"
    client.mkdir()
    entry = {
        "session_path": LIVE + r"\2026-12-22_1",
        "work_dir": LIVE + r"\2026-12-22_1\packing\DHL",
        "packing_list_path": r"\\server\share\elsewhere\DHL.json",
    }
    outside = {"session_path": LIVE + r"\..\..\x", "work_dir": ""}
    data = {"version": srm.SessionRegistryManager.REGISTRY_VERSION, "sessions": {"a": entry, "b": outside}}
    (client / "registry_index.json").write_text(json.dumps(data), encoding="utf-8")
    return srm.SessionRegistryManager(_Profiles(tmp_path)), client, data


def test_a_test_build_reads_stored_paths_as_its_own(copied_registry, monkeypatch):
    manager, client, _data = copied_registry
    monkeypatch.setattr(srm, "is_test_build", lambda: True)
    sessions = manager.read_registry("M")["sessions"]
    assert Path(sessions["a"]["session_path"]) == client / "2026-12-22_1"
    assert Path(sessions["a"]["work_dir"]) == client / "2026-12-22_1" / "packing" / "DHL"
    assert sessions["a"]["packing_list_path"] == ""
    assert sessions["b"] == {"session_path": "", "work_dir": ""}


def test_a_release_reads_stored_paths_as_written(copied_registry):
    manager, _client, data = copied_registry
    assert manager.read_registry("M")["sessions"] == data["sessions"]
