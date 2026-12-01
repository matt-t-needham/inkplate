"""The planner export → the planner screens (DECISIONS §31). Synthetic data."""

import json
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone

import pytest

import config
import planner_source

GENERATED = datetime(2026, 11, 24, 4, 0, tzinfo=timezone.utc)   # 20:00 on the 23rd, LA


def _make_card(owner: str, n: int) -> dict:
    """A size x size card, its first three squares done and its last empty."""
    return {"id": f"{owner}-{n}", "owner": owner, "size": n, "title": owner.capitalize(),
            "squares": [{"row": i // n, "col": i % n,
                         "summary": f"Square {i}" if i < n * n - 1 else "",
                         "done": i < 3, "done_at": None} for i in range(n * n)]}


def _export(**over) -> dict:
    cards = [_make_card(o, n) for o in planner_source.OWNER_TAGS for n in planner_source.SIZES]
    return {"schema_version": 3, "generated_at": GENERATED.isoformat(), "cards": cards,
            "next_up": {"matt": {"id": "t1", "text": "Sort the shed"}, "kass": None,
                        "together": {"id": "t2", "text": "Book a table"}},
            "completed": [], "calendar": []} | over


@pytest.fixture()
def export(tmp_path, monkeypatch):
    """Write an export where config points; returns the writer."""
    path = tmp_path / "inkplate.json"
    monkeypatch.setattr(config, "PLANNER_EXPORT", path)
    monkeypatch.setattr(planner_source, "_failures", 0)

    def write(**over):
        path.write_text(json.dumps(_export(**over)))
    return write


@pytest.fixture()
def los_angeles():
    # POSIX rule rather than a zone name: no tzdata needed in the image.
    old = os.environ.get("TZ")
    os.environ["TZ"] = "PST8PDT,M3.2.0,M11.1.0"
    time.tzset()
    yield
    if old is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_export_maps_to_the_daily_screen_with_local_done_dates(export, los_angeles):
    """Next-up items in M, K, MK order (a null owner skipped); a done_at
    after UTC midnight but before LA midnight is still the LA day before."""
    export(completed=[
        {"kind": "todo", "id": "t9", "owner": "together", "text": "Late one",
         "done_at": "2026-11-24T07:59:59.000000Z"},          # 23:59:59 on the 23rd, LA
        {"kind": "square", "id": "krista-3:0:0", "owner": "krista", "card": "krista-3",
         "text": "Square 0", "row": 0, "col": 0,
         "done_at": "2026-11-24T08:00:00.000000Z"}])                   # 00:00 on the 24th
    p = planner_source.get_planner(date(2026, 11, 23), now=GENERATED)
    assert p["todos"]["open"] == [{"owner": "m", "title": "Sort the shed"},
                                  {"owner": "mk", "title": "Book a table"}]
    assert [(t["owner"], t["date"]) for t in p["todos"]["done"]] == [
        ("mk", "2026-11-23"), ("kr", "2026-11-24")]
    assert (p["example"], p["example_events"], p["stale"]) == (False, True, None)


def test_offline_marker_from_exactly_twice_the_cadence(export, los_angeles):
    export()
    limit = GENERATED + timedelta(seconds=config.PLANNER_STALE_S)
    today = date(2026, 11, 23)
    assert planner_source.get_planner(today, now=limit - timedelta(seconds=1))["stale"] is None
    # The export's own time, not the render's: the same text every render.
    for later in (limit, limit + timedelta(hours=1)):
        assert planner_source.get_planner(today, now=later)["stale"] == \
            "Planner offline since 20:00"


def test_unusable_export_falls_back_to_the_labelled_stub_and_escalates(export, caplog):
    caplog.set_level(logging.WARNING, logger="inkplate.planner")
    today = date(2026, 11, 23)
    export(schema_version=2)
    levels = []
    for _ in range(3):
        p = planner_source.get_planner(today)
        assert p["example"] is True and p["stale"] is None
        levels.append(caplog.records[-1].levelname)
    assert levels == ["WARNING", "WARNING", "ERROR"]
    assert planner_source.get_bingo(today, "matt", 4)["example"] is True


def test_the_panes_card_choice_is_the_card_drawn(data_dir, fake_data, export, monkeypatch):
    """The bingo screen draws the owner and size chosen on the pane, and a
    new choice re-renders at the next wake, not the next slot, and tells
    the device to redraw. Jeremy's 5x5 has an empty square."""
    import renderer
    import screens
    import state
    drawn = []
    real = screens._bingo
    monkeypatch.setattr(screens, "_bingo", lambda w, h, card: drawn.append(card) or real(w, h, card))
    export()
    state.update_config(screen="bingo", bingo_owner="kass", bingo_size=3)
    m1 = renderer.ensure_fresh()
    assert renderer.ensure_fresh()["rendered_at"] == m1["rendered_at"]
    state.update_config(bingo_owner="jeremy", bingo_size=5)
    m2 = renderer.ensure_fresh()
    assert (m1["bingo_card"], m2["bingo_card"]) == ("kass-3", "jeremy-5")
    assert m2["image_version"] == m1["image_version"] + 1
    assert [(c["example"], c["owner"], c["size"], len(c["squares"])) for c in drawn] == \
        [(False, "k", 3, 9), (False, "j", 5, 25)]


def test_a_card_missing_from_the_export_is_the_stubs_in_the_chosen_shape(export, caplog):
    caplog.set_level(logging.WARNING, logger="inkplate.planner")
    export(cards=[c for c in _export()["cards"] if c["id"] != "krista-3"])
    card = planner_source.get_bingo(date(2026, 11, 23), "krista", 3)
    assert (card["example"], card["owner"], card["size"], len(card["squares"])) == \
        (True, "kr", 3, 9)
    assert "cards has no krista-3" in caplog.records[-1].getMessage()


@pytest.mark.parametrize("bad", ["count", "empty_done"])
def test_a_malformed_card_falls_back_to_the_stub(export, bad):
    """A 5x5 card with a 4x4's sixteen squares, or an empty square that is
    done: the whole export is unusable, not just that card."""
    card = _make_card("kass", 5)
    if bad == "count":
        card["squares"] = _make_card("kass", 4)["squares"]
    else:
        card["squares"][-1]["done"] = True
    cards = [c for c in _export()["cards"] if c["id"] != "kass-5"] + [card]
    export(cards=cards)
    assert planner_source.get_bingo(date(2026, 11, 23), "matt", 3)["example"] is True
