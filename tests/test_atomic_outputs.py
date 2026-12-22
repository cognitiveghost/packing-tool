"""A failed write leaves the previous config, report or export as it was."""

import json

import pandas as pd
import pytest

from packing_tool.atomic_file import atomic_path
from shared import atomic_write


def _others(folder, name):
    return [p.name for p in folder.iterdir() if p.name != name]


def test_a_successful_write_replaces_the_file(tmp_path):
    target = tmp_path / "report.xlsx"
    target.write_bytes(b"old")
    with atomic_path(target) as temp:
        assert temp.suffix == ".xlsx"
        pd.DataFrame({"a": [1]}).to_excel(temp, index=False)
    assert pd.read_excel(target)["a"].tolist() == [1]
    assert _others(tmp_path, "report.xlsx") == []


def test_a_write_that_fails_half_way_keeps_the_old_file_and_no_temp(tmp_path):
    target = tmp_path / "export.csv"
    target.write_text("old", encoding="utf-8")
    with pytest.raises(OSError, match="disk full"), atomic_path(target) as temp:
        temp.write_text("half", encoding="utf-8")
        raise OSError("disk full")
    assert target.read_text(encoding="utf-8") == "old"
    assert _others(tmp_path, "export.csv") == []


def test_a_failed_config_save_keeps_the_old_config(profile_manager, monkeypatch):
    profile_manager.create_client_profile("ATOM", "Atom")
    path = profile_manager.clients_dir / "CLIENT_ATOM" / "packer_config.json"
    before = path.read_text(encoding="utf-8")

    def _half_then_fail(data, handle, **_kwargs):
        handle.write("{")
        raise OSError("share is down")

    monkeypatch.setattr(atomic_write.json, "dump", _half_then_fail)
    config = json.loads(before)
    config["sku_mapping"] = {"1": "A"}
    assert profile_manager.save_client_config("ATOM", config) is False
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before
    assert not list(path.parent.glob(".*_tmp_*"))
