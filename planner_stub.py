"""EXAMPLE DATA, all made up: the fallback when the planner export is missing
or unusable (or no bingo card is chosen, or the export lacks it), and the
events when the planner has no calendar feed (its export's `calendar` is
null; planner_source, DECISIONS §37); `example: True` makes the screen say
so. See DECISIONS §26.
"""

from datetime import date, timedelta

# (weekday 0 = Monday, "HH:MM" | None | "all day", owner, title)
_EVENTS = [
    (0, "07:00", "m", "Gym"),
    (0, "09:30", "m", "Stand-up"),
    (0, "12:30", "k", "Lunch with Priya"),
    (0, None, "mk", "Parcel collect"),
    (1, "08:00", "m", "Car service"),
    (1, "09:30", "k", "Dentist"),
    (1, "15:00", "k", "School run, then swimming with the twins"),
    (1, None, "mk", "Pick up dog food"),
    (2, "10:00", "m", "Team review"),
    (2, "19:00", "mk", "Dinner at Tom's"),
    (3, "11:00", "k", "Vet"),
    (3, "14:00", "mk", "Plumber"),
    (3, None, "m", "Pay council tax"),
    (4, "07:00", "mk", "Bins"),
    (4, "19:30", "k", "Film club"),
    (5, "all day", "mk", "Bin day"),
    (5, "11:00", "mk", "Birthday brunch at the harbour cafe"),
    (5, "20:00", "m", "Gig"),
    (6, "09:00", "mk", "Market"),
    (6, "13:00", "m", "Football"),
    (6, "19:00", "mk", "Dinner at Sam's"),
]

# Every owner's next item: Jeremy and Krista's are squares of cards marked
# "as todos" (DECISIONS §36), and there is a second one for Matt.
_OPEN = [
    ("m", "Book MOT"), ("k", "Call the vet"), ("mk", "Plan Christmas food"),
    ("j", "Learn three chords"), ("kr", "Swim a mile"), ("m", "Renew car tax"),
]

# (days before today it was done, owner, title)
_DONE = [(1, "m", "Send invoice"), (2, "k", "Renew passport"),
         (3, "mk", "Fix shower door")]


def get_planner(today: date) -> dict:
    """{"events": [{date, time, all_day, owner, title}], "todos": {"open":
    [{owner, title}], "done": [{owner, title, date}]}, "example": True}.
    Dates are ISO strings; `time` is "HH:MM" or None (untimed or all day).

    The contract the real sources must meet: events are per-day occurrences
    in local time; the adapter expands multi-day and overnight events into
    one entry per day; end times are dropped."""
    monday = today - timedelta(days=today.weekday())
    events = [{"date": (monday + timedelta(days=wd)).isoformat(),
               "time": None if t in (None, "all day") else t,
               "all_day": t == "all day", "owner": owner, "title": title}
              for wd, t, owner, title in _EVENTS]
    done = [{"owner": owner, "title": title,
             "date": (today - timedelta(days=ago)).isoformat()}
            for ago, owner, title in _DONE]
    return {"events": events,
            "todos": {"open": [{"owner": o, "title": t} for o, t in _OPEN],
                      "done": done},
            "example": True}


# A made-up 4x4 bingo card, the example the bingo screen draws: a full
# second row (a line shows), an empty square and a long summary that wraps
# (the planner allows 200 characters, DECISIONS §36). "x" = done, "" = an
# empty square.
_BINGO = [
    [("Run 10k", ""), ("Bake bread", "x"),
     ("Swim in the sea every month of the year, even January", ""), ("Ukulele", "")],
    [("Fix bike", "x"), ("Plant bulbs", "x"), ("Museum day", "x"), ("Camp out", "x")],
    [("Read books", ""), ("Make pasta", ""), ("Try climbing", "x"), ("Write letters", "")],
    [("Live gig", ""), ("Hike peak", ""), ("", ""), ("New recipe", "")],
]


def get_bingo() -> dict:
    """{"title", "owner" (tag), "size", "squares": [{row, col, summary,
    done}] in reading order, "example": True}: the shape
    planner_source.get_bingo returns from the real export. Drawn when no
    card is chosen or the chosen one can't be had (DECISIONS §35)."""
    n = len(_BINGO)
    return {"title": "Example card", "owner": "mk", "size": n,
            "squares": [{"row": r, "col": c, "summary": _BINGO[r][c][0],
                         "done": _BINGO[r][c][1] == "x"}
                        for r in range(n) for c in range(n)],
            "example": True}
