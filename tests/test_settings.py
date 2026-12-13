from datetime import timedelta

import pytest
import yaml

from pulse.settings import SETTINGS_PATH, SettingsError, load_settings


def write(tmp_path, **changes):
    data = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) | changes
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_project_settings_are_valid():
    settings = load_settings()
    assert settings.window_weeks == 12
    assert settings.play_store.zone.utcoffset(None) == timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("changes", [
    {"window_weeks": 7},
    {"window_weeks": 13},
    {"max_words": 251},
    {"window_weeks": 8, "min_span_weeks": 9},
    {"windw_weeks": 12},
])
def test_invalid_settings_are_rejected(tmp_path, changes):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, **changes))


def test_missing_file(tmp_path):
    with pytest.raises(SettingsError, match="not found"):
        load_settings(tmp_path / "none.yaml")
