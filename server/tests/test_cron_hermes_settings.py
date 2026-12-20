"""`NEXUS_CRON_HERMES_DIR` (Phase 4, PR A3a, plan C1, C2): off by default, a local absolute folder
named exactly `cron`, checked before resolution; refusals name the variable, never the path."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from conftest import tailscale_json
from conversations_support import junction, needs_windows, symlink_or_skip
from cron_hermes_support import cron_dir, fake_secret, stat_calls, write_jobs

from nexus.app import create_app
from nexus.config import Settings
from nexus.cron_hermes import settings as cron_settings
from nexus.cron_hermes.section import CronReader
from nexus.cron_hermes.settings import CronSettings, check_dir

VARIABLE = "NEXUS_CRON_HERMES_DIR"


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_absent_or_blank_is_off_and_touches_nothing(monkeypatch, tmp_path, raw):
    if raw is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, raw)
    seen = stat_calls(monkeypatch, tmp_path)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: pytest.fail("connect"))

    settings = CronSettings.from_env()

    assert settings.hermes_dir is None
    assert CronReader.configured(settings) is None
    assert seen == []


def test_the_default_settings_are_off():
    assert Settings(data_dir=Path("data")).cron == CronSettings()
    assert CronSettings().hermes_dir is None


def test_a_set_folder_is_read_from_the_environment(monkeypatch, tmp_path):
    folder = cron_dir(tmp_path)
    monkeypatch.setenv(VARIABLE, str(folder))
    assert CronSettings.from_env().hermes_dir == folder


def _refused_names(tmp_path: Path) -> list[str]:
    return ["cron", "C:cron", str(tmp_path / "Cron"), str(tmp_path / "cron."),
            str(tmp_path / "crons"), str(tmp_path / "cron" / "jobs.json"),
            r"\\serveur\partage\cron", r"\\?\C:\hermes\cron", r"\\.\C:\hermes\cron",
            "//serveur/partage/cron", "/\\serveur/partage/cron"]


@pytest.mark.parametrize("index", range(11))
def test_relative_misnamed_unc_or_device_paths_are_refused_at_start(monkeypatch, tmp_path,
                                                                     index):
    raw = _refused_names(tmp_path)[index]
    monkeypatch.setenv(VARIABLE, raw)
    seen = stat_calls(monkeypatch, tmp_path)

    with pytest.raises(ValueError) as caught:
        CronSettings.from_env()

    assert str(caught.value).startswith(VARIABLE)
    # `cron` alone is also the expected name, which the message states.
    assert (raw == "cron" or raw not in str(caught.value)) and "serveur" not in str(caught.value)
    assert seen == []


def test_the_dataclass_refuses_the_same_paths(tmp_path):
    with pytest.raises(ValueError, match=VARIABLE):
        CronSettings(hermes_dir=tmp_path / "Cron")
    with pytest.raises(ValueError, match=VARIABLE):
        CronSettings(hermes_dir="cron")  # type: ignore[arg-type]


def test_a_seeded_value_never_reaches_the_message(monkeypatch, tmp_path):
    monkeypatch.setenv(VARIABLE, str(tmp_path / fake_secret()))
    with pytest.raises(ValueError) as caught:
        CronSettings.from_env()
    assert fake_secret() not in str(caught.value)
    assert fake_secret() not in repr(caught.value.__context__)


def test_a_missing_folder_does_not_stop_the_start(tmp_path):
    settings = CronSettings(hermes_dir=tmp_path / "absent" / "cron")
    assert CronReader.configured(settings) is not None


def test_a_file_named_cron_is_refused_at_start(tmp_path):
    (tmp_path / "cron").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match=VARIABLE) as caught:
        CronReader.configured(CronSettings(hermes_dir=tmp_path / "cron"))
    assert str(tmp_path) not in str(caught.value)


def test_a_symlinked_folder_is_refused(tmp_path):
    target = cron_dir(tmp_path / "vrai")
    link = tmp_path / "lien" / "cron"
    link.parent.mkdir()
    symlink_or_skip(link, target, directory=True)
    with pytest.raises(ValueError, match=VARIABLE):
        CronReader.configured(CronSettings(hermes_dir=link))


@needs_windows
def test_a_junction_folder_is_refused(tmp_path):
    target = cron_dir(tmp_path / "vrai")
    link = tmp_path / "lien" / "cron"
    link.parent.mkdir()
    junction(link, target)
    with pytest.raises(ValueError, match=VARIABLE):
        CronReader.configured(CronSettings(hermes_dir=link))


@needs_windows
def test_a_junction_above_the_folder_is_admitted(tmp_path):
    real = tmp_path / "vrai"
    folder = cron_dir(real)
    write_jobs(folder)
    above = tmp_path / "au-dessus"
    junction(above, folder.parent)
    resolved = check_dir(above / "cron")
    assert os.path.samefile(resolved, folder)


def test_check_dir_tells_missing_from_refused(tmp_path):
    with pytest.raises(cron_settings.CronDirMissing):
        check_dir(tmp_path / "absent" / "cron")
    (tmp_path / "cron").write_text("x", encoding="utf-8")
    with pytest.raises(cron_settings.CronDirRefused):
        check_dir(tmp_path / "cron")


def test_create_app_refuses_a_refused_folder(tmp_path):
    (tmp_path / "cron").write_text("x", encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "data",
                        cron=CronSettings(hermes_dir=tmp_path / "cron"))
    with pytest.raises(ValueError, match=VARIABLE):
        create_app(settings, nodes_runner=tailscale_json)


def test_create_app_without_the_setting_has_no_reader(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data"), nodes_runner=tailscale_json)
    assert app.state.cron is None
