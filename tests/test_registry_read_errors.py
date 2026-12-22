"""A registry that cannot be read is an error on the Sessions page, not an empty list."""

import pytest

import packing_tool.session_registry_manager as registry_module
from gui.workers import RegistryRefreshWorker
from packing_tool.session_registry_manager import SessionRegistryManager


@pytest.fixture
def registry(profile_manager, monkeypatch):
    monkeypatch.setattr(registry_module, "REGISTRY_READ_RETRY_SECONDS", 0)
    profile_manager.create_client_profile("M", "M")
    return SessionRegistryManager(profile_manager)


def test_a_missing_registry_is_empty(registry):
    assert registry.get_all_entries("M") == []


def test_a_damaged_registry_raises(registry):
    path = registry._get_registry_path("M")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{half", encoding="utf-8")
    with pytest.raises(OSError, match="could not be read"):
        registry.get_all_entries("M")


def test_the_refresh_reports_the_failure(registry, qtbot):
    path = registry._get_registry_path("M")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{half", encoding="utf-8")
    worker = RegistryRefreshWorker(registry, "M")
    done, failed = [], []
    worker.refresh_complete.connect(lambda *a: done.append(a))
    worker.refresh_failed.connect(lambda *a: failed.append(a))
    worker.run()
    assert done == []
    assert failed[0][0] == "M"
