from datetime import date, timedelta

import screens
from test_screens import _figure_plate


def test_week_runs_monday_to_sunday_and_turns_over_on_monday():
    sunday, monday = date(2026, 11, 22), date(2026, 11, 23)
    week = screens._week(sunday)
    assert (week[0], week[-1]) == (date(2026, 11, 16), sunday)
    assert screens._week(monday)[0] == monday


def _open(**counts):
    """counts[owner] open items each, ranked; listed rank-last first, so
    the order shown comes from the ranks, not the list."""
    return [{"owner": o, "title": f"{o}{r}", "rank": r}
            for o, n in counts.items() for r in reversed(range(n))]


def test_open_rows_go_round_robin_by_rank_and_an_owner_who_runs_out_is_skipped():
    """K has one, so the first six are M's and MK's thirds after the
    seconds, not five; past six the round-robin carries on."""
    rows = screens._todo_rows({"open": _open(mk=4, k=1, m=3)})
    assert [t["title"] for t, _ in rows] == ["m0", "k0", "mk0", "m1", "mk1", "m2", "mk2", "mk3"]


DONE = [{"owner": "m", "title": "morning", "done_at": "2026-11-17T09:00:00+00:00",
         "date": "2026-11-17"},
        {"owner": "k", "title": "evening", "done_at": "2026-11-17T12:00:00-08:00",
         "date": "2026-11-17"},
        {"owner": "mk", "title": "noon", "done_at": "2026-11-17T13:00:00+01:00",
         "date": "2026-11-17"},
        {"owner": "m", "title": "before", "done_at": "2026-11-16T23:00:00+00:00",
         "date": "2026-11-16"}]


def test_done_rows_follow_the_open_ones_latest_first():
    """Done items come after every open one, latest first by when they
    were done, to the second, across offsets."""
    rows = screens._todo_rows({"open": _open(k=1), "done": DONE})
    assert [(t["title"], d) for t, d in rows] == [
        ("k0", False), ("evening", True), ("noon", True), ("morning", True), ("before", True)]


def test_daily_and_dashboard_placements_are_independent(data_dir, fake_data):
    import state
    _figure_plate().save(fake_data["animal"]["path"])
    fake_data["animal"]["file"] = "File:Fox.tif"
    state.update_config(portrait_layout="hero")
    # The daily layout is landscape only; portrait shows the print whole and
    # ignores it (DECISIONS §30).
    dash, day = screens.dashboard(1200, 1600), screens.daily(1600, 1200)
    tall = screens.daily(1200, 1600)
    state.update_config(image_placements={"File:Fox.tif": {"daily": {"x": 0.2, "y": 0, "scale": 1.3}}})
    assert screens.dashboard(1200, 1600).tobytes() == dash.tobytes()
    assert screens.daily(1600, 1200).tobytes() != day.tobytes()
    assert screens.daily(1200, 1600).tobytes() == tall.tobytes()
    state.update_config(image_placements={"File:Fox.tif": {
        "hero": {"x": 0.2, "y": 0, "scale": 1.3}, "landscape": {"x": 0.2, "y": 0, "scale": 1.3}}})
    assert screens.daily(1600, 1200).tobytes() == day.tobytes()


def _ink_runs(img, x0, x1):
    """Vertical runs of rows with any ink between x0 and x1."""
    runs, start = [], None
    for y in range(img.height):
        inked = any(img.getpixel((x, y)) != (255, 255, 255) for x in range(x0, x1))
        if inked and start is None:
            start = y
        elif not inked and start is not None:
            runs.append((start, y))
            start = None
    return runs


def test_sparse_days_keep_their_date_column_clear_of_the_next_day():
    """A day with one event or none is still as tall as its date and
    weekday: the next day's date starts below the weekday label."""
    planner = {"events": [{"date": "2026-11-16", "time": "09:00", "owner": "m",
                           "title": "x"}], "todos": {}}
    img, _ = screens._daily(1600, 1200, None, planner, date(2026, 11, 18))
    x = screens.DAILY_MARGIN + 4
    # Date number and weekday label per day: if a date runs into the previous
    # day's weekday label, two runs merge and the count drops.
    assert len(_ink_runs(img, x, x + 70)) == 14


def test_daily_print_is_full_bleed_and_fades_only_on_its_inner_edge():
    """Landscape: a scene covers the daily box at full opacity right up to
    the frame's top, right and bottom; only the inner left edge fades into
    the paper."""
    import tempfile
    from PIL import Image
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        Image.new("RGB", (900, 1200), (20, 20, 20)).save(f.name)
        img, _ = screens._daily(1600, 1200, {"path": f.name, "common_name": "x"},
                                {"events": [], "todos": {}}, date(2026, 11, 16))
    x0 = screens._daily_art_box(1600, 1200)[0]
    for xy in ((1599, 600), (1300, 1199), (1599, 1199), (1599, 700), (1300, 1180)):
        assert img.getpixel(xy)[0] < 40, xy                  # opaque at the border
    assert img.getpixel((x0, 800)) == (255, 255, 255)        # transparent at the inner edge
    assert 40 < img.getpixel((x0 + 40, 800))[0] < 255         # fading in across it


def test_daily_figure_covers_its_box():
    """Landscape: full bleed applies to a figure on paper too: it is drawn
    over the whole box, not contained in it as the dashboard does."""
    import tempfile
    from PIL import Image
    box = screens._daily_art_box(1600, 1200)
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        _figure_plate().save(f.name)
        art = screens._draw_art(Image.new("RGB", (1600, 1200), "white"), {"path": f.name},
                                box, lambda v: v, lambda v: v, mode="daily", layout="daily")
    assert art.rect == box


def _week_planner(monday):
    return {"events": [{"date": (monday + timedelta(days=i)).isoformat(), "time": "11:00",
                        "all_day": False, "owner": "m", "title": "Vet"} for i in range(7)],
            "todos": {}}


def test_days_before_today_are_faded_and_the_rest_full_strength():
    """Landscape: days before today in DAILY_FADED."""
    monday = date(2026, 11, 16)
    img, _ = screens._daily(1600, 1200, None, _week_planner(monday), monday + timedelta(days=3))
    x = screens.DAILY_MARGIN + 4
    numerals = _ink_runs(img, x, x + 70)[::2]            # date number, weekday, ...
    assert len(numerals) == 7
    darkest = [min(img.crop((x, y0, x + 70, y1)).convert("L").getdata()) for y0, y1 in numerals]
    assert all(v > 60 for v in darkest[:3]), darkest     # Mon-Wed faded
    assert all(v < 20 for v in darkest[3:]), darkest     # Thursday on at full strength


def test_date_number_top_is_level_with_the_first_events_capitals():
    monday = date(2026, 11, 16)
    img, _ = screens._daily(1600, 1200, None, _week_planner(monday), monday)
    x = screens.DAILY_MARGIN + 4
    numeral = _ink_runs(img, x, x + 70)[0]
    time_top = _ink_runs(img, x + 84, x + 150)[0][0]     # "11:00" in the time column
    assert abs(numeral[0] - time_top) <= 1


def _sheet(tmp_path, name, size, ink, fill=(30, 30, 30), paper=(238, 234, 224)):
    from PIL import Image, ImageDraw
    sheet = Image.new("RGB", size, paper)
    ImageDraw.Draw(sheet).rectangle(ink, fill=fill)
    path = tmp_path / f"{name}.jpg"
    sheet.save(path)
    return str(path)


# ── portrait: the washing line (DECISIONS §38) ────────────────────────────────

WEDNESDAY = date(2026, 11, 18)
MONDAY = date(2026, 11, 16)


def _events(per_day, title="Event"):
    """per_day[i] events on the week's day i, each with a unique title."""
    return [{"date": (MONDAY + timedelta(days=i)).isoformat(), "time": f"{8 + j % 12:02d}:00",
             "all_day": False, "owner": "m", "title": f"{title} {i}.{j}"}
            for i, n in enumerate(per_day) for j in range(n)]


def _texts(monkeypatch):
    """Every string drawn from now on."""
    from PIL import ImageDraw
    drawn, real = [], ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        drawn.append(text)
        return real(self, xy, text, *a, **k)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    return drawn


def _chosen(monkeypatch):
    """Each line _choose_line picks, with what it was given."""
    lines, real = [], screens._choose_line

    def spy(*a):
        lines.append((real(*a), a))
        return lines[-1][0]
    monkeypatch.setattr(screens, "_choose_line", spy)
    return lines


def _pictures(tmp_path):
    animal = {"path": _sheet(tmp_path, "plate", (1500, 1800), (300, 300, 1200, 1500)),
              "common_name": "fox", "native": "the Northern Hemisphere", "year": "1864"}
    photo = {"id": "a", "path": _sheet(tmp_path, "p", (1920, 1440), (0, 0, 1920, 1440), (90, 120, 60)),
             "place": "Portland, Oregon", "taken": "2026-08-19"}
    return animal, photo


def test_line_grows_into_the_height_the_week_leaves_and_no_further(monkeypatch, tmp_path):
    """A quiet week gets the largest line, a packed one the smallest; in
    between, the largest step that still leaves the week its natural
    height, so every event shows."""
    animal, photo = _pictures(tmp_path)
    lines = _chosen(monkeypatch)
    lo, hi = screens.LINE_S
    for per_day, want in (([1] * 7, hi), ([12] * 7, lo)):
        screens._daily(1200, 1600, animal, {"events": _events(per_day), "todos": {}}, WEDNESDAY, [photo])
        assert lines[-1][0].s == want, per_day
    texts = _texts(monkeypatch)
    week = [4] * 7
    screens._daily(1200, 1600, animal, {"events": _events(week), "todos": {}}, WEDNESDAY, [photo])
    line, (days, cards, items, gap) = lines[-1]
    assert lo < line.s < hi
    assert not [t for t in texts if t.endswith(" more")]               # all shown
    room = screens.WEEK_BOTTOM - screens._natural_week(days)
    assert line.bottom + gap <= room
    bigger = screens._line_layout(line.s + screens.LINE_S_STEP, cards, items)
    assert bigger.bottom + gap > room


def test_a_day_that_does_not_fit_ends_with_how_many_it_hides(monkeypatch):
    """Rows never shrink: a day one event past what fits gives up a row,
    its last saying "+2 more" (the two it can't show); one event fewer
    shows them all, with no "+N more"."""
    texts = _texts(monkeypatch)
    shown = {}
    for n in range(14, 30):
        texts.clear()
        screens._daily(1200, 1600, None, {"events": _events([n]), "todos": {}}, WEDNESDAY)
        more = [t for t in texts if t.endswith(" more")]
        titles = [t for t in texts if t.startswith("Event 0.")]
        if more:
            assert more == ["+2 more"] and len(titles) == n - 2, (n, more, len(titles))
            assert shown[n - 1] == n - 1                                # the boundary
            break
        shown[n] = len(titles)
    else:
        raise AssertionError("no day overflowed")


def _cards(lines):
    """The chains' cards on the line last chosen."""
    return [item for _, col in lines[-1][0].chains for item, _ in col]


def test_a_quiet_week_hangs_more_than_six_todos_and_keeps_the_week_whole(monkeypatch, tmp_path):
    """Spare height goes to the chain: past the preferred six, still above
    where the week starts at its natural height, with both pictures. With
    more open todos than fit, every slot is a real todo in order: no
    "+N more" card takes the last one."""
    animal, photo = _pictures(tmp_path)
    lines = _chosen(monkeypatch)
    planner = {"events": _events([1] * 7), "todos": {"open": _open(m=4, k=4, mk=4)}}
    screens._daily(1200, 1600, animal, planner, WEDNESDAY, [photo])
    line, (days, _, _, gap) = lines[-1]
    cards = _cards(lines)
    assert len(cards) > screens.TODO_PREFERRED
    assert len(line.polaroids) == 2
    assert line.bottom + gap <= screens.WEEK_BOTTOM - screens._natural_week(days)
    assert len(cards) < 12
    assert cards == screens._todo_rows(planner["todos"])[:len(cards)]


def test_done_todos_fill_the_slots_open_ones_leave_without_moving_the_pictures(monkeypatch, tmp_path):
    """Two open todos on a roomy week leave slots; the latest done items
    fill them, newest first. The pictures hang exactly as they do with no
    done items: done ones never shrink or drop a polaroid."""
    animal, photo = _pictures(tmp_path)
    lines = _chosen(monkeypatch)
    # Weeks where six open todos would shrink both pictures, or drop one.
    for per_day in ([3] * 7, [5] * 7):
        events = _events(per_day)
        screens._daily(1200, 1600, animal, {"events": events, "todos": {"open": _open(m=1, k=1)}},
                       WEDNESDAY, [photo])
        bare = lines[-1][0]
        screens._daily(1200, 1600, animal,
                       {"events": events, "todos": {"open": _open(m=1, k=1), "done": DONE}},
                       WEDNESDAY, [photo])
        filled = lines[-1][0]
        assert (filled.s, filled.polaroids) == (bare.s, bare.polaroids), per_day
        if per_day[0] == 3:                     # room to spare: done items fill it
            cards = [(t["title"], d) for t, d in _cards(lines)]
            assert cards[:4] == [("m0", False), ("k0", False), ("evening", True), ("noon", True)]


def test_a_packed_week_drops_a_polaroid_but_never_a_preferred_todo(monkeypatch, tmp_path):
    """When the preferred six don't fit beside both pictures even at the
    smallest line, the recent photo hangs alone and the six still show
    (in three chains). Todos beat the week too: a week too full for even
    that still gets six cards, and gives up rows instead, ending by
    WEEK_BOTTOM."""
    animal, photo = _pictures(tmp_path)
    lines = _chosen(monkeypatch)
    blocks, real = [], screens._plan_week
    monkeypatch.setattr(screens, "_plan_week", lambda days, h: blocks.append((h, real(days, h))) or blocks[-1][1])
    todos = {"open": _open(m=4, k=4, mk=4)}
    for per_day in range(1, 13):
        screens._daily(1200, 1600, animal, {"events": _events([per_day] * 7), "todos": todos},
                       WEDNESDAY, [photo])
        if len(lines[-1][0].polaroids) == 1:
            break
    line, (days, cards, rows, gap) = lines[-1]
    assert [h.card.kind for h in line.polaroids] == ["photo"]
    assert len(_cards(lines)) >= screens.TODO_PREFERRED
    both = screens._line_layout(screens.LINE_S[0], cards, rows[:screens.TODO_PREFERRED])
    assert both.bottom + gap > screens.WEEK_BOTTOM - screens._natural_week(days)
    blocks.clear()
    screens._daily(1200, 1600, animal, {"events": _events([12] * 7), "todos": todos},
                   WEDNESDAY, [photo])
    assert len(lines[-1][0].polaroids) == 1
    shown = _cards(lines)
    assert shown == screens._todo_rows(todos)[:len(shown)]        # all real todos ...
    assert len(shown) >= screens.TODO_PREFERRED                   # ... at least the six
    for h, col in blocks:
        assert col[-1].y + col[-1].h <= h          # the week ends by WEEK_BOTTOM


def test_print_foot_says_name_then_where_and_when_without_placeholders():
    full = {"common_name": "grey heron", "native": "the Northern Hemisphere", "year": "1700-1880"}
    assert screens._print_foot(full) == ("Grey heron", "Northern Hemisphere - 1700-1880")
    assert screens._print_foot({**full, "year": None}) == ("Grey heron", "Northern Hemisphere")
    assert screens._print_foot({**full, "native": ""}) == ("Grey heron", "1700-1880")
    assert screens._print_foot({"common_name": "fox"}) == ("Fox", None)


def test_only_days_before_today_are_greyed_by_a_checker(monkeypatch):
    """Past days lose every pixel with x + y even (pure white), so the
    dither keeps them as an exact half-tone; today and later keep theirs."""
    blocks, real = [], screens._plan_week
    monkeypatch.setattr(screens, "_plan_week", lambda days, h: blocks.append(real(days, h)) or blocks[-1])
    lines = _chosen(monkeypatch)
    img, _ = screens._daily(1200, 1600, None, {"events": _events([2] * 7), "todos": {}}, WEDNESDAY)
    line, (_, _, _, gap) = lines[-1]
    y0 = line.bottom + gap
    for (x, w), col, first in zip(screens.WEEK_COLS, blocks, (0, 4)):
        for i, b in enumerate(col):
            px = img.load()
            even = [px[x_, y_] for y_ in range(round(y0 + b.y), round(y0 + b.y + b.h))
                    for x_ in range(x, x + w) if (x_ + y_) % 2 == 0]
            inked = any(p != (255, 255, 255) for p in even)
            assert inked == (MONDAY + timedelta(days=first + i) >= WEDNESDAY), (first + i)


def test_the_line_never_draws_over_the_week_or_the_notes(monkeypatch, tmp_path):
    """Whatever the print's and the photo's shapes, one card or two (or
    two photos, DECISIONS §39), the line and everything on it (corners, shadows, strings, pegs) lands
    above the week and clear of the offline marker under it: the page
    drawn with the line differs from it drawn without only on paper,
    above the line's bottom."""
    from PIL import ImageChops
    plates = {"tall": _sheet(tmp_path, "tall", (500, 1800), (180, 200, 320, 1600)),
              "wide": _sheet(tmp_path, "wide", (2400, 600), (150, 220, 2250, 420))}
    photos = {None: None,
              "tall": {"id": "a", "path": _sheet(tmp_path, "p-tall", (1440, 1920), (0, 0, 1440, 1920), (90, 120, 60)),
                       "place": "Brooklyn Bridge, New York, United States", "taken": "2026-08-19"},
              "wide": {"id": "b", "path": _sheet(tmp_path, "p-wide", (2560, 1440), (0, 0, 2560, 1440), (90, 120, 60)),
                       "place": None, "taken": "2026-08-19"}}
    todos = {"open": [{"owner": o, "title": "Something to do that wraps", "rank": r}
                      for o in ("m", "k", "mk") for r in range(4)]}
    real = screens._draw_line
    lines = _chosen(monkeypatch)
    # The largest line; one where the chains fill beside both pictures; the
    # smallest, with one picture and three chains.
    for per_day in ([1] * 7, [3] * 7, [12] * 7):
        planner = {"events": _events(per_day), "todos": todos, "stale": "Calendar offline",
                   "example_events": True}
        for plate, path in plates.items():
            animal = {"path": path, "common_name": "fox", "native": "the Northern Hemisphere",
                      "year": "1864"}
            shots = [(k, [p] if p else [], False) for k, p in photos.items()]
            shots.append(("two photos", [photos["tall"], photos["wide"]], True))
            for shot, shown, two in shots:
                case = (per_day[0], plate, shot)
                monkeypatch.setattr(screens, "_draw_line", real)
                img, _ = screens._daily(1200, 1600, animal, planner, WEDNESDAY, shown, two)
                line = lines[-1][0]
                monkeypatch.setattr(screens, "_draw_line", lambda *a: None)
                bare, _ = screens._daily(1200, 1600, animal, planner, WEDNESDAY, shown, two)
                drawn = ImageChops.difference(img, bare).convert("L").point(lambda v: 255 if v else 0)
                page_ink = bare.convert("L").point(lambda v: 255 if v < 255 else 0)
                assert ImageChops.multiply(drawn, page_ink).getbbox() is None, case
                assert drawn.getbbox()[3] <= round(line.bottom), (case, drawn.getbbox(), line.bottom)


def test_no_photo_hangs_the_print_alone_and_no_print_hangs_the_photo_alone(tmp_path):
    """A photo that can't be read draws exactly the print-only page; with
    no print the photo still hangs, alone; with neither, nothing hangs."""
    animal, photo = _pictures(tmp_path)
    planner = {"events": [], "todos": {}}
    alone, _ = screens._daily(1200, 1600, animal, planner, WEDNESDAY, [])
    gone = {**photo, "path": str(tmp_path / "gone.jpg")}
    assert screens._daily(1200, 1600, animal, planner, WEDNESDAY, [gone])[0].tobytes() == alone.tobytes()
    img, art = screens._daily(1200, 1600, None, planner, WEDNESDAY, [photo])
    assert any(g > r + 30 for _, (r, g, b) in img.crop(art.rect).getcolors(1 << 20))
    missing = {**animal, "path": str(tmp_path / "gone.jpg")}
    assert screens._daily(1200, 1600, missing, planner, WEDNESDAY, [])[1] is None


def test_long_place_shrinks_to_the_smallest_size_then_drops_its_region():
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    place = "Brooklyn Bridge, New York"
    big, small = 36, 28
    w = d.textlength(place, font=screens._hand(small, screens.POLAROID_HAND_W[0]))
    assert screens._fit_place(d, place, w, (big, small)) == (place, small)
    assert screens._fit_place(d, place, w - 1, (big, small)) == ("Brooklyn Bridge", big)


def test_two_photos_replace_the_print_on_the_portrait_line_only(data_dir, fake_data, monkeypatch, tmp_path):
    """With line_pictures two_photos (DECISIONS §39) the portrait line hangs
    two photo cards and no print, asking Immich for two; with no photo at
    all the print hangs, so the line is never bare. Landscape never asks
    for photos and still draws the print."""
    import datasources
    import state
    _figure_plate().save(fake_data["animal"]["path"])
    _, photo = _pictures(tmp_path)
    asked, have = [], [photo, {**photo, "id": "b"}]
    monkeypatch.setattr(datasources, "get_photos", lambda n=1, day=None, period_days=1: asked.append(n) or have[:n])
    drawn, real_art = [], screens._draw_art
    monkeypatch.setattr(screens, "_draw_art", lambda *a, **k: drawn.append(a[1]) or real_art(*a, **k))
    lines = _chosen(monkeypatch)
    state.update_config(line_pictures="two_photos")
    screens.daily(1200, 1600)
    assert asked == [2]
    assert [h.card.kind for h in lines[-1][0].polaroids] == ["photo", "photo"]
    have.clear()
    screens.daily(1200, 1600)
    assert [h.card.kind for h in lines[-1][0].polaroids] == ["print"]
    asked.clear()
    screens.daily(1600, 1200)
    assert asked == [] and [a["common_name"] for a in drawn] == ["fox"]


def test_day_weather_lands_on_blank_paper_from_today_on_and_moves_nothing(monkeypatch):
    """In the tightest week there is (columns full, one-event days at the
    smallest gap and at the page's foot), whichever day is today and even
    at a three-digit high: the weather touches no other ink but today's
    sparkles, the line and the week stay where they were, and days before
    today have none."""
    from PIL import ImageChops
    monkeypatch.setattr(screens, "_sparkles", lambda *a: None)
    forecast = {(MONDAY + timedelta(days=i)).isoformat(): {"code": 95, "tmax": 42.0} for i in range(7)}
    planner = {"events": _events([1, 12, 12, 1, 1, 12, 1]), "todos": {}}
    for i in range(7):
        today = MONDAY + timedelta(days=i)
        bare, _ = screens._daily(1200, 1600, None, planner, today)
        img, _ = screens._daily(1200, 1600, None, planner, today, forecast=forecast)
        drawn = ImageChops.difference(img, bare).convert("L").point(lambda v: 255 if v else 0)
        ink = bare.convert("L").point(lambda v: 255 if v < 255 else 0)
        assert ImageChops.multiply(drawn, ink).getbbox() is None, i
        assert drawn.getbbox()[3] < 1600 - 4, i
        shown = [len(_ink_runs(ImageChops.invert(drawn).convert("RGB"), x, x + screens.WEEK_DAY_W))
                 for x, _ in screens.WEEK_COLS]
        assert shown == [max(0, 4 - i), min(3, 7 - i)], i


def test_todays_sparkles_lie_under_everything_whole_and_change_only_by_day(monkeypatch):
    """Over four weeks of todays in the tightest week: every black pixel
    drawn without the sparkles is there with them, no star is cut by the
    frame or touched by a faded day's checker (which would grey it), and
    they differ from the day before but not between renders of one day."""
    from PIL import Image, ImageChops
    stars, fades, before = [], [], None
    real, real_fade = screens._sparkles, screens._knock_out

    def spy(img, *a):
        alone = Image.new("RGB", img.size, "white")
        real(alone, *a)
        stars.append(alone.convert("L").point(lambda v: 255 if v < 255 else 0))
        real(img, *a)
    monkeypatch.setattr(screens, "_knock_out", lambda img, rect: fades.append(rect) or real_fade(img, rect))
    for i in range(28):
        today = MONDAY + timedelta(days=i)
        events = [{**e, "date": (date.fromisoformat(e["date"]) + timedelta(days=i - i % 7)).isoformat()}
                  for e in _events([1, 12, 12, 1, 1, 12, 1])]
        planner = {"events": events, "todos": {}}
        monkeypatch.setattr(screens, "_sparkles", lambda *a: None)
        bare, _ = screens._daily(1200, 1600, None, planner, today)
        monkeypatch.setattr(screens, "_sparkles", spy)
        fades.clear()
        img, _ = screens._daily(1200, 1600, None, planner, today)
        black = bare.convert("L").point(lambda v: 255 if v == 0 else 0)
        changed = ImageChops.difference(img, bare).convert("L").point(lambda v: 255 if v else 0)
        assert ImageChops.multiply(changed, black).getbbox() is None, today
        x0, _, _, y1 = stars[-1].getbbox()
        assert x0 > 0 and y1 < 1600, today
        assert len(fades) == i % 7
        for rect in fades:
            assert stars[-1].crop(tuple(map(round, rect))).getbbox() is None, (today, rect)
        assert stars[-1].tobytes() != before, today
        before = stars[-1].tobytes()
    assert img.tobytes() == screens._daily(1200, 1600, None, planner, today)[0].tobytes()
