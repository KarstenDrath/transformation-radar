"""Shared test setup."""

from __future__ import annotations

from pathlib import Path

import pytest

from scanner import report


@pytest.fixture(autouse=True)
def _berichte_nie_in_den_echten_ordner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test may write into the configured report folder.

    config/lauf.yaml points at a shared SharePoint folder. A test that reads the
    real configuration would put test workbooks there for everyone to see, or
    fail on a machine where the folder is not synced. Calls with an explicit
    config_dir still reach the real function, so it stays testable.
    """
    echt = report.berichte_ordner
    ordner = tmp_path / "berichte-test"
    ordner.mkdir()

    def ersatz(config_dir: Path | None = None) -> Path:
        return echt(config_dir) if config_dir is not None else ordner

    monkeypatch.setattr(report, "berichte_ordner", ersatz)
