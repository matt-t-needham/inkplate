import json

import pytest

import state


def test_defaults_when_no_file(data_dir):
    cfg = state.load_config()
    assert cfg == state.DEFAULT_CONFIG


def test_update_and_reload(data_dir):
    state.update_config(refresh_minutes=30, screen="palette_test", tethered=True)
    cfg = state.load_config()
    assert cfg["refresh_minutes"] == 30
    assert cfg["screen"] == "palette_test"
    assert cfg["tethered"] is True


def test_refresh_minutes_clamped(data_dir):
    assert state.update_config(refresh_minutes=0)["refresh_minutes"] == 1
    assert state.update_config(refresh_minutes=99999)["refresh_minutes"] == 24 * 60


def test_unknown_screen_rejected(data_dir):
    with pytest.raises(ValueError):
        state.update_config(screen="nope")


def test_the_retired_planner_screen_migrates_to_daily(data_dir):
    """"planner" followed the export's view, which export v3 dropped; its
    nearest is the daily screen, not the generic fallback (dashboard)."""
    data_dir.mkdir(parents=True)
    (data_dir / "config.json").write_text(json.dumps({"screen": "planner"}))
    assert state.load_config()["screen"] == "daily"


def test_corrupt_config_falls_back(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "config.json").write_text("{not json")
    assert state.load_config() == state.DEFAULT_CONFIG


def test_version_bump(data_dir):
    v0 = state.load_config()["image_version"]
    assert state.bump_version()["image_version"] == v0 + 1


def test_checkin_roundtrip_newest_first(data_dir):
    state.log_checkin({"boot_count": 1})
    state.log_checkin({"boot_count": 2})
    got = state.read_checkins()
    assert [c["boot_count"] for c in got] == [2, 1]
    assert all("ts" in c for c in got)


def test_ndjson_cap(data_dir, monkeypatch):
    import config
    monkeypatch.setattr(config, "MAX_EVENT_LINES", 10)
    for i in range(25):
        state.log_event("render", f"e{i}")
    lines = (data_dir / "events.ndjson").read_text().splitlines()
    assert len(lines) <= 11  # cap/2 kept after trim, +1 for the triggering append
    assert json.loads(lines[-1])["message"] == "e24"  # newest survive


def test_snow_config_validation(data_dir):
    import pytest
    import state
    cfg = state.update_config(show_snow=False, snow_location_name="Timberline",
                              snow_latitude=45.33, snow_longitude=-121.71)
    assert (cfg["show_snow"], cfg["snow_location_name"]) == (False, "Timberline")
    with pytest.raises(ValueError):
        state.update_config(snow_latitude=95)


def test_battery_percent_curve():
    import state
    assert state.battery_percent(4.25) == 100
    assert state.battery_percent(4.20) == 100
    assert state.battery_percent(3.75) == 50
    assert state.battery_percent(3.775) == 55
    assert state.battery_percent(3.20) == 0
    assert state.battery_percent(None) is None
    assert state.battery_percent("junk") is None
    assert state.battery_percent(0.0) is None   # ADC not wired / no battery


def test_image_rotations_validation(data_dir):
    import pytest
    cfg = state.update_config(image_rotations={"File:A.tif": 90, "File:B.tif": 450,
                                               "File:C.tif": 0, "File:D.tif": -90})
    # normalised to 0..270, zero entries dropped, reloads intact
    assert cfg["image_rotations"] == {"File:A.tif": 90, "File:B.tif": 90, "File:D.tif": 270}
    assert state.load_config()["image_rotations"] == cfg["image_rotations"]
    with pytest.raises(ValueError):
        state.update_config(image_rotations={"File:A.tif": 45})
    with pytest.raises(TypeError):
        state.update_config(image_rotations=["File:A.tif"])


def test_concurrent_mutations_to_different_keys_both_survive(data_dir):
    """A writer that starts during another's load-save must not be overwritten."""
    import threading
    import time
    inside = threading.Event()

    def slow_mark(cfg):
        inside.set()
        time.sleep(0.2)     # the window a load-outside-the-lock would lose
        return {"reviewed_images": cfg["reviewed_images"] + ["File:A.tif"]}

    t = threading.Thread(target=state.mutate, args=(slow_mark,))
    t.start()
    inside.wait(5)
    state.mutate(lambda cfg: {"image_placements": {
        **cfg["image_placements"], "File:B.tif": {"hero": {"x": 0.1, "y": 0, "scale": 1}}}})
    t.join(5)
    cfg = state.load_config()
    assert cfg["reviewed_images"] == ["File:A.tif"]
    assert "File:B.tif" in cfg["image_placements"]
