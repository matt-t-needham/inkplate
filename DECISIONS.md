# Decision log

Decisions made autonomously while scaffolding (2026-09-17), with the
reasoning. Anything here is revisitable — nothing is load-bearing enough that
changing it later is expensive, except where noted.

## 1. Dumb device, smart server (the big one)
**Chosen:** the HTPC renders complete, pre-dithered frames; the device is a
generic "download PNG, show it, sleep" poller.
**Over:** rendering on the device (drawing text/shapes in firmware), or
ESPHome-managed rendering.
**Why:** every dashboard iteration becomes a Python edit + browser refresh
instead of a USB flash cycle. Firmware converges to a tiny, stable program you
flash once or twice ever. Also sidesteps the riskiest unknown — a brand-new
board whose library may be immature at delivery — by using only its most basic
capability (draw an image). The 16 MB PSRAM makes full-frame PNG handling
comfortable.

## 2. Arduino/C++ firmware, not MicroPython or ESPHome
**Why Arduino:** it's Soldered's primary supported path (their examples,
docs, and library land there first); the poller is ~200 lines and barely
changes, so the C++ ergonomics tax is paid once; deep-sleep power behavior is
most predictable there.
**Why not MicroPython:** second-class support at launch for a new board, and
firmware simplicity means Python's iteration advantage buys little here — the
iteration all happens server-side.
**Why not ESPHome:** it was only *pledged* for delivery, and its model
(device renders widgets from YAML) fights decision #1. Worth a look later if
you want Home-Assistant-native sensors, but not as the display path.
**Why not a different board entirely** (Pi Zero + panel, etc.): the panel is
the product here; a Pi burns ~100 mW idle (days of battery, not months), and
the ESP32-S3 with 16 MB PSRAM is generously specced for a poller. There is no
better-suited architecture for battery e-paper. (See docs/esp32-primer.md for
the ESP32 background.)

## 3. Pillow rendering, not headless-browser HTML screenshots
**Chosen:** screens are Python functions drawing with Pillow.
**Why:** zero heavy deps (a headless Chromium is ~400 MB and its own failure
domain), deterministic output, trivially testable offline, and e-paper layouts
want big/bold/exact drawing rather than CSS flow anyway.
**Cost:** no CSS niceties. If a future screen really wants HTML, add a
renderer that screenshots via Playwright *as another screen function* — the
registry doesn't care where pixels come from. Revisit-cost: low.

## 4. Pre-dithering on the server, Floyd-Steinberg, saturated palette
The server quantizes to exactly six colors (Pillow's C-core FS dither,
~150 ms/frame). The device does **no** pixel processing — `drawImage(...,
dither=false)`. Dither targets are the saturated ideals (pure red/green/…)
that vendor tooling assumes; the *preview* additionally offers a muted
"panel sim" remap because real pigment is duller than RGB, and judging layouts
against neon colors misleads. If the panel's real response makes some ink
render poorly, adjust `palette.DITHER_PALETTE` weights server-side — firmware
untouched.

## 5. Poll, don't push — and "tethered mode" for development
A deep-sleeping ESP32 has its radio off; nothing can reach it, so true push is
physically impossible in the battery-powered design. "Render now → push" in
the pane = render + version bump, picked up at the device's next wake.
For bring-up and rapid iteration, **tethered mode** (a config flag the device
reads at every check-in) keeps it awake polling every few seconds — push-like
latency while on USB power. This is the honest version of every e-paper
project's update story.

## 6. Version-gated redraws
The device stores the last-drawn `image_version` in RTC memory and does a
~100-byte `GET /api/display/meta` before deciding to download/redraw. A
Spectra full refresh is ~20 s of visible flashing and the single biggest
battery cost — unchanged content must never trigger one. This also means the
hourly render cadence and the device wake cadence can drift independently
without waste.

## 7. Cadence is server-owned
The device is told how long to sleep in every response (`sleep_seconds`).
Changing cadence in the pane needs no reflash; a device that misses the memo
simply picks it up next wake. Bounds enforced server-side: 1 min–24 h.

**Anchored slots (2026-10-24):** `sleep_seconds` is the time to the next
wake slot, not a flat interval. Slots run every `refresh_minutes` from
`refresh_anchor` (local "HH:MM", default 06:00) and restart there each day
(`renderer.slot_window`), so a cadence that doesn't divide 24 h (150 min)
still refreshes at 06:00 — the day's last gap is just shorter (04:30 → 06:00).
A render is stale once it predates the current slot. The RTC drifts, so a wake
within `WAKE_GRACE_S` (10 min) before a slot is treated as that slot instead
of sleeping a few minutes and waking again.

## 8. FastAPI service on port 3008, compose-managed, test-gated Docker build
Follows the house pattern exactly (bix-demucs structure, bix-ai's
test-gate Dockerfile). 3008 is used (3007 in the map was free on paper but an unmanaged "Whats Playing?" host service already held it). Logs rotate to
`bix-infra/logs/inkplate/app.log`; mutable state is a bind mount of
`inkplate_dash/data`. LAN-only — not added to the Cloudflare tunnel: the
device and the pane both live on the LAN, and the pane is unauthenticated by
design (exposing it publicly would need Cloudflare Access first).

## 9. Metrics-page integration via nginx proxy
The metrics site (:9000) gets a `location /inkplate/` proxying to the
container over the `bix` docker network, and a sidebar link (same pattern as
the Steam control page). The pane uses only relative URLs so it works
identically at `:3008/` and `:9000/inkplate/`. Chosen over embedding panels
into `generate_metrics.py` itself — the pane is live/interactive and the
metrics page is a static hourly regeneration; an iframe/proxy boundary keeps
them decoupled.

## 10. State on disk as JSON/ndjson, no database
`config.json` (atomic tmp+replace) plus self-capping ndjson logs for events
and device check-ins. Volumes match the workload: one writer, tiny records,
newest-N reads. Same reasoning as bix-demucs's file-based job tracking.

## 11. Timezone pinned to America/Los_Angeles
The container gets `TZ=America/Los_Angeles` (read from the host's
/etc/timezone) so on-panel timestamps are local. A dashboard that's wrong
about what time it is looks broken even when it isn't.

## 12. Firmware written blind, flagged honestly
The sketch targets the documented Soldered Inkplate API but the 13SPECTRA is
a new board — every call most likely to differ is marked `VERIFY-ON-ARRIVAL`
in the sketch and listed in the README checklist, rather than pretending the
code is known-good. Wi-Fi credentials live in a gitignored `config.h`.

## 13. (superseded by #14) Placeholder + three test screens now, content later
Per the brief, no real content yet. But the test screens (alignment, palette,
dither) aren't filler — they're the bring-up instruments for day one, each
isolating one class of hardware fault (geometry, color mapping, tone
rendering).

---

*Added 2026-09-17, second pass — the real dashboard content.*

## 14. The dashboard screen: weather + talking point + animal print + optional now-playing
Four widgets, each degrading independently (a dead API shows an "unavailable"
box or yesterday's data, never a blank panel). All data flows through
`datasources.py`: disk-cached, TTL'd, stale-on-error.

## 15. Weather from Open-Meteo
Keyless, free for non-commercial use, one call returns current conditions +
3-day min/max/sunrise/sunset in the location's own timezone — and it's the
API the Inkplate vendor's own examples use. Icons are drawn with Pillow
primitives (sun/cloud/rain/snow/storm/fog from WMO codes) — six flat inks
suit drawn shapes far better than any icon font. Location defaults to the
HTPC's IP geolocation (Portland, OR) and is editable in the pane.

## 16. Talking points from a curated local bank, not an API
~120 questions written into `questions.py` (personal / philosophy / politics /
ethics: moral, medical, computing, global). Online question APIs are flaky
and icebreaker-grade; a local bank is editable, reviewable, and free of a
failure mode. Selection is date-seeded: deterministic within a day, no
repeats until the full bank cycles (~4 months). Refreshes daily as asked.

## 17. Animal engravings from Wikimedia Commons' Iconographia Zoologica
A ~25k-print collection of 19th-century zoological engravings (University of
Amsterdam) — exactly the requested genre, keyless API, thumbnail rendering
included. Daily deterministic pick from ~60 curated animals (searched by
Latin genus — filenames are Latin binomials; common-name search once returned
a pigeon for "owl"). Scans are full sheets, so `_prep_engraving` auto-crops
to the printed figure (5% inset + dark-pixel bbox, guarded) and stretches an
adaptive white point so aged paper dithers to clean white. Rejected: Met/
Cleveland APIs (thin, coin-polluted results), BHL/Smithsonian (API keys).

## 18. Now-playing (rage.bix) implemented but OFF by default — and the fix
that makes it feasible at all: **content-hash versioning**. `image_version`
now bumps only when the dithered pixels actually change, so the device —
which redraws only on a version change — never wastes a ~20s flashing refresh
on identical content. With now-playing enabled, renders go stale every
`NOW_PLAYING_RENDER_TTL_S` (120s) instead of the cadence, but the device only
redraws when the song actually changed. It's still only sensible on mains
power with a short device cadence (on battery at 60min the song is stale on
arrival — as the original brief suspected). Feed: the unmanaged
"Whats Playing?" service's `/api/now?channel=2` on :3007.

## 19. "Render now → push" stays force-bump
With hash versioning, a forced bump redraws even identical content — kept
deliberately as the recovery path for a garbled panel.

## 20a. Multi-corpus animal art (2026-09-17, fourth pass)
One collection meant one visual voice. `COLLECTIONS` in `datasources.py` now
rotates daily across seven historical corpuses on Commons: Iconographia
Zoologica (Amsterdam, 1700-1880 — the backstop: its filenames are binomials,
so it titles every animal), Gessner's *Historiae animalium* (Zürich, 1551 —
the drawn-from-a-traveler's-tale genre), Buffon (Paris, 1749), Brehm
(Leipzig, 1863), and for birds Catesby (England drawing the Americas, 1731),
Audubon (America, 1827) and Gould (London, 1840). The animal list grew to
~85 with a `kind` field (birds-only corpuses gate on it) — Amazon/tropical
birds, platypus, narwhal, and other early-depiction bait included.
**Correctness rule learned the fun way:** a full-text search match is not a
depiction — a Gessner page of sea monsters *mentions* rhinos. Only files
whose *title* names the beast are accepted; a collection without one is
skipped for that day. The caption carries the whole story without labeling
the joke: "Rhinoceros · Rhinoceros indicus · of South Asia · as depicted by
Conrad Gessner, Zürich, 1551". Anatomy-plate filter extended to French and
English tokens (Buffon's beaver-gland diagrams, no thank you).

## 43. Emoji, and each day's weather in the week (2026-12-15)
Matt's decisions: emoji in event names, todos and bingo squares are drawn
in black and white, and each day of the week shows its weather and high
without taking extra space.

- **Emoji** (`emoji_text.py`): Pillow has no font fallback, so an emoji
  DejaVu or Michroma lacks came out as an empty box. Those characters,
  and only those, are drawn from Noto Emoji: outline art in the text's
  ink. Colour emoji would dither to speckle at 28 px. A joined sequence
  (family, skin tone, gendered pose) shows its first emoji and a flag
  its two letters: joining them needs libraqm's shaping, and having that
  in the image would also shift all the other text a little.
- **The day's weather** (portrait only) is an icon and the high in °C
  under the weekday, from today on; a past day has none. It
  ends at most 7 px past the shortest day, in the gap every day leaves,
  so nothing moves for it.
- **Today** has a solid black bar down its left, hugging the frame (or
  the rule, Fri-Sun), as tall as its events; its date is drawn as any
  other day's (amends §38's disc). Tried and dropped: a black box (ugly)
  and scattered amber stars. Amber is a red and yellow dot pattern, and
  on the real panel it looked like a stain: **small shapes need one pure
  ink**, whatever the preview shows.
- **"Nothing on"** is set like an event title, where the titles start.
- **The forecast is cached 6 h** (`FORECAST_TTL_S`), apart from the
  dashboard's 30 min: a high that moves a degree is a 20 s redraw.

## 42. The todo chain fills with done items, never "+N more" (2026-12-04)
Matt's decisions, amending §41 for the portrait chain and the landscape list:

- **No "+N more" card.** It took a whole card slot to say something
  nobody acts on from the wall. That slot shows another real todo;
  rows past what fits are simply not shown.
- **Done items fill leftover slots.** Open items come first, in §41's
  round-robin; when they don't fill the chain, the most recently done
  items fill the rest (newest first). Before, done items showed only
  when nothing was open, so a short open list left the chain half
  empty.
- **Only open items size the line.** `_choose_line` makes room for up
  to `TODO_PREFERRED` *open* items (shrinking the pictures, then
  dropping to one); done items only take slots the open ones leave at
  that layout, so they never shrink or drop a picture.
- Landscape's list follows the same fill rule. The week's per-day
  "+N more" (§38) is unchanged: there it says events are hidden.

## 41. The todo chain runs long; planner export v6 (2026-12-04)
Matt's decisions: the daily screen's todos are Matt's, Kass's and both
(M, K, MK) only, the top two of each by preference, and done items only
when nothing is open. For the portrait line: "todos first; pictures
shrink, or show just one picture if there's a lot going on." This amends
§36's list and §38's four-card chain; landscape keeps its list, now
filled the same way. The export moved to `schema_version` 6 and the
panel reads only v6 (a v5 file is unusable, stub + log, §31), so the
two deploy together.

- **Export v6** is v5 (§37) with `next_up` replaced by `open`: every
  owner key (all five), each a list of at most 10 (`OPEN_MAX`) of that
  owner's open items, best first, each shaped and checked as a v5
  `next_up` item was (a todo only for matt, kass or together; a square
  only of one of its owner's cards). A missing owner, an eleventh item
  or a bad item is an unusable export. `completed` is unchanged.
- **Only M, K and MK** reach the daily screen, open or done
  (`planner_source.DAILY_OWNERS`); Jeremy's and Krista's cards still
  count as todos on the planner and their tags stay for the bingo card.
  Each open item carries its `rank` in its owner's list; each done item
  its full `done_at` with its local `date` for display.
- **Open, then done.** While anything is open only open items show,
  round-robin by rank (M1, K1, MK1, M2, K2, MK2, M3, ...), an owner who
  has run out skipped: the first six (`TODO_PREFERRED`) are two each
  when everyone has two, and when K has one, M's and MK's thirds fill in
  so it is still six. With nothing open the done items show, the most
  recently completed first, by `done_at` to the second (two the same
  day in the order they were done). The count is whatever fits, not a
  fixed cap; past it the last card says "+N more".
- **The chain's length** (`_choose_line`). The line, polaroids and
  chains, may run down to where the week starts at its natural height,
  the limit the line already kept. In order: the largest s at which the
  first six cards ("+N more" included) fit; if even s = 1.0 with both
  polaroids can't hold them, one polaroid hangs instead, the day's
  first photo (the recent one, §40; the print when there is no photo),
  which leaves room for three chains, and the largest s for that. Then,
  at that layout, cards are added in the round-robin's order while they
  still fit, so a quiet week hangs a long chain (eight in one chain
  beside the largest pictures) and a busy one two chains of four. Todos
  beat the week too: a week too full for six even beside one polaroid
  at s = 1.0 still hangs the six (then a "+N more" card when there
  are more), and the week starts below them, its fullest days giving up
  rows to "+N more" as in §38; it never runs past the bottom.
- **Chains side by side**: as many as the room right of the polaroids
  holds, up to three (`CHAIN_COLS`), each card at least `CHAIN_MIN_W`
  (280) wide and at most 306; one chain alone may be 330. Two polaroids
  at about the smallest line leave room for two; one leaves room for
  three. Cards split evenly in reading order, down the first chain
  then the next. A judgement call: the brief had dropping a polaroid
  make room for a second chain, but two already fit beside both at s =
  1.0, so only a third chain makes the drop worth anything.

## 40. A recent photo and an older one (2026-12-02)
Matt: "It should pick one from the last two weeks, and one between 2 months
and 18 months ago. If only one image is being displayed on the Inkplate, use
the recent one." This amends the single 18-month window of §32 and §39; the
junk filter, preview retries, store, failure and retry rules still hold.

- **The first photo** (`pick`: the one that hangs alone, and the first slot
  with two photos) is recent: taken in the last `PHOTO_RECENT_DAYS` (14)
  days (`takenAfter`).
- **The second photo** (`second`, two-photos mode only) is older: taken
  between 18 and 2 calendar months ago (`PHOTO_OLDER_MONTHS`, Immich
  `takenAfter` + `takenBefore`). It is never the first's asset.
- **Each slot has its own search** (`_pick_photo(day, slot, exclude)`), so
  one-photo mode asks only for the recent one, and a second asked for
  later the same day is the older one. Next photo re-picks the recent one;
  Next photos re-picks both, each from its own window.
- **Fallbacks**, when a window has no usable camera photo (the manager's
  assumption, kept simple; each step is logged at INFO):
  recent: last 14 days, then 2-18 months, then any date;
  older: 2-18 months, then anything before 2 months, then any date. A
  quiet fortnight still shows a photo rather than none.
- **A failed second** after a new first leaves the first hanging alone,
  warned once and retried after `PHOTO_RETRY_S`, as §39's "only one usable
  photo" did.

## 39. Two photos on the line, and a Next photo button (2026-12-02)
Matt asked for a "next photos" button like the animal one, with the option
of two photos on the line instead of one animal and one photo, and for the
pane to be called Inkplate.

- **Line pictures** (config `line_pictures`: `print_photo`, the default,
  or `two_photos`; anything else loads as the default, and the pane's API
  rejects it). The pane shows the choice under the screen switcher while
  Daily is the screen, with a hint that it is portrait only. With two
  photos the portrait daily line hangs two different Immich photos, each
  with its place/date foot, in the print's and the photo's slots (width
  and tilt by position, so the line keeps its geometry and the second
  still drops on its own string). Landscape daily and the dashboard keep
  the print: they have no photo slot.
- **A missing second photo** (no key, Immich down, too few usable photos)
  leaves the first hanging alone, warned once per attempt as §32 does. With
  no photo at all the print comes back, so the line is never bare: a
  judgement call, since an empty line looks broken rather than chosen.
- **The store** keeps §32's shape and adds to it: `photo.json` is
  `{"pick", "second", "tried"}`. `pick` is unchanged, so the existing cache
  loads after deploy, and an older build can still read a newer file. A
  second photo asked for later the same day (the pane switched modes) is
  added to the day's first, never the same asset. Previews of both picks
  are never pruned. Every pick goes through the same search, junk filter,
  18-month window and preview retries.
- **Next photo / Next photos** (`POST /api/cycle {"what": "photo"}`)
  re-picks the photo, or both photos in two-photos mode, from one search
  that excludes every photo stored now, so it never returns one already
  up. The picks are stored as the day's, so they hold all day and survive
  restarts, and a `config` event names them. On any failure (no key: 409;
  Immich down, or not enough new photos: 502) nothing changes, a WARNING
  goes to the log and an `error` event to the pane, and the pane shows the
  message beside the button. Immich is the part most likely to be down, so
  it is an inline message, not the animal button's dialog. In one-photo
  mode a stored second photo is kept, for a later switch to two photos.
- **Re-render on change.** The render meta records `line_pictures`, so the
  preview re-renders when it changes, as it does for the screen and the
  bingo card. The content hash still decides the version: switching modes
  on the dashboard redraws nothing on the panel.
- **The name.** The pane's title and heading say "Inkplate" (the heading in
  the suite style, weight 300 with the peach dot); the review page is
  "Review prints · Inkplate". The directory, service, compose name and
  package keep `inkplate_dash`: only what Matt reads changed.

## 38. The portrait daily screen: a washing line (2026-12-02)
Matt chose "Washing line, arrangement 2" from the mockups: a whimsical
look, and the calendar gets the room. It replaces §30's and §32's
portrait layout (the week down the left half, the caption, the twine
down the right). Landscape is unchanged.

- **The line** is a twine sagging across the top. On its left the print
  and the day's photo hang side by side as polaroids, each held by a
  yellow clothes peg outlined in black; on its right the open todos hang
  as a chain of fixed-size cards (306x96, tag and up to two lines of
  26 px text, a done one faded and struck through with its date), the
  top card on a short string from a peg, each next one from the card
  above by a knotted string. At most 4 cards: past that the 4th reads
  "+N more", N the rows it stands for (the list's selection, §36,
  unchanged). At the smallest line they hang as two chains of two, so
  a packed week's line stays as low as the old header.
- **The line grows into spare height.** Its scale s runs 1.0 to 1.75
  (at 1.0 the print card is 210 px wide and the photo 236). s is the
  largest step of 0.01 that still leaves the week its natural height,
  every event shown: a quiet week gets big pictures, a packed one s = 1.
  As s grows the photo drops lower on its own string through a punched
  hole (by half the print's height at 1.75), so the pair fills height
  rather than width.
- **Polaroids** are drawn by the existing pipeline at their final size
  (the picture resized once from its source). Border and foot are
  shares of the card's width (7%, 30%), as in the mockup. The window
  keeps the picture's shape within limits: a print outside 0.7-1.3 is
  shown whole on white; a photo is cropped to 1.0-4:3, so a portrait
  photo is square as in the mockup, cut mostly from the bottom (30% of
  the cut from the top), where faces aren't. Either polaroid hangs alone
  when the other is missing.
- **The print's foot** says what the caption said, by hand: the common
  name, then "<native range> - <year>" ("Northern Hemisphere -
  1700-1880"), a leading "the" dropped. A missing field drops its part
  and the " - "; never a placeholder. The wording lives in
  `_print_foot`. The photo's foot is unchanged (place / date, §32).
- **The caption block and any date header are gone.** The polaroid's
  foot carries the name; today is marked in the week.
- **The week**: two columns under the line, Mon-Thu and Fri-Sun,
  divided by a dashed rule (no rule under the line). Fixed sizes at
  every load: 52 px rows, 28 px titles, 21 px Michroma times (ALL DAY
  smaller), 34 px outline tags in the owners' colours (J's green left
  as it is), Michroma day number and weekday. Text never shrinks: a
  title that doesn't fit is cut after a whole word with an ellipsis,
  else mid-word. A column that doesn't fit makes its fullest day give
  up a row at a time, its last row becoming "+N more" (serif italic);
  no row is cut in half, and no day goes below two rows while a fuller
  one can give more. Spare height is shared between the days, at most
  70 px per gap. An empty day says "Nothing on".
- **Today** is a black disc behind its number: a shape, not a colour.
  (A bar since §43.)
- **Past days** are drawn normally, then faded by laying a 1 px white
  checker over the block, knocking out half the ink. The checker is pure
  paper on pure ink, so Floyd-Steinberg passes it through unchanged (as
  the bingo dobber's stipple, §31); checked on the dithered previews:
  past days read as faded but every letter holds. This replaces
  `DAILY_FADED` grey for portrait days; landscape keeps the grey.
- **Notes**: the offline marker (§31, §37) and the "Example data" /
  "Example events" label sit in one row just under the line, at the
  left, and the week starts below them.

## 37. Real calendar events from Google, via the planner (2026-12-01)
Matt's decisions: the daily screen's week shows Matt's and Kass's real
Google calendars, read from their **secret iCal URLs**. The **planner**
fetches them, not this container, so the URLs (secrets) stay out of a
LAN-facing service, and the panel keeps reading one file. Only those two
calendars; an event on both is **MK**. The export moved to
`schema_version` 5 and the panel reads only v5 (a v4 file is unusable,
stub + log, §31), so the two deploy together.

- **Export v5** is v4 (§36) with a required `calendar`: null, or
  `{fetched_at, events}`. `fetched_at` is the oldest last successful
  fetch among the feeds, an ISO timestamp with an offset, or null when a
  feed has never fetched. `events` covers Monday of this local week to
  Sunday of next, already in the §26 contract (per-day occurrences in
  local time, end times dropped): `{date: YYYY-MM-DD, time: "HH:MM"
  (00:00-23:59) | null, all_day, owner: matt | kass | together, title}`.
  All day means a null time; the title is a string that isn't blank.
  Any violation is an unusable export (§31), not a dropped event.
- **Null vs empty.** Null means the planner has no feeds configured: the
  events stay the stub's and the footer says "Example events". An object
  means real events, mapped to the M, K, MK tags, and no label; an empty
  list is a real empty week, never example data.
- **Calendar offline.** When `fetched_at` is `CALENDAR_STALE_S` (6 h)
  old or more, the daily page shows the §31 offline marker (triangle
  with "!" and words) saying "Calendar offline since HH:MM" (local, with
  day and month when not today, like the planner's), or "Calendar
  offline" when a feed never fetched. The events still draw. A stale
  export's own "Planner offline" marker wins: one marker, and the
  export's age is the bigger problem. The bingo screen has no calendar
  and is unchanged.

## 36. Cards as todos, long text; planner export v4 (2026-12-01)
Matt's decisions on the planner: a square's text is no longer two words
or 24 characters but up to 200 characters on one line, and a card's name
up to 200. Each card has an "as todos" toggle: when on, its open squares
with text count as todos for the card's owner, Jeremy and Krista
included, though they own no real todos. The export moved to
`schema_version` 4 and the panel reads only v4 (a v3 file is unusable,
stub + log, §31), so the two deploy together.

- **Export v4** is v3 (§35) with: cards carry a required `as_todos`
  (true or false); `next_up` has all five owner keys, each null or
  `{kind: "todo" | "square", id, text}`. A square item also names its
  `card`, which must be in `cards` with that owner, and `card_name`. A
  todo item is only for matt, kass or together. A missing owner key, a
  todo for Jeremy or Krista, or a square naming another owner's or an
  unknown card is an unusable export. Not checked: that the named card
  has `as_todos` on (the planner decides what is next), and `id`, which
  the panel never uses.
- **Daily list.** Open rows now come from all five owners, M, K, MK, J,
  KR, one each from the export. A square's row is its text alone,
  without its card's name, so rows stay short; a long one is cut with an
  ellipsis like any title. The list still interleaves up to two per
  owner (the stub has a second M) but shows at most `DAILY_OPEN_MAX` (6)
  open rows, so the portrait list is never taller than before and never
  climbs into the polaroids.
- **Long summaries on the card.** A summary wraps to as many lines as
  fit its cell (`BINGO_PAD` inside the rules), at the largest size in the
  card size's `BINGO_TEXT_PX` range that holds it, shrinking to the
  floor; at the floor the most lines that fit are filled and the last is
  cut with an ellipsis after a whole word. A done summary wraps inside
  its dobber: each line is at most the chord at its outer edge within
  `BINGO_TEXT_IN_DISC` of the radius, so the block is lens-shaped rather
  than the old rectangle, and a line whose first word wouldn't fit there
  is dropped rather than cut mid-word. The two-word, word-per-line rule
  in the disc (§31) and every short summary's size are unchanged. At the
  floor a long done summary in a 5x5 is small (18 px over the stipple,
  with its white halo) but reads; it shows its first 30-60 characters.
- **Card names** were already cut with an ellipsis to the header row
  (§35); a 90-character name was checked in both orientations.
- **Stub.** The example list has an open row for each of the five
  owners, and the example card has one long summary so the wrap shows.

## 35. Person-made bingo cards, picked by person then name (2026-12-01)
Matt's decision on the planner: cards are no longer the fixed fifteen
`<owner>-<size>`. People make cards with a **name** and a fixed **size**
(3, 4 or 5); an owner (matt, kass, together, jeremy, krista) can have any
number of cards, including none. This replaces §34's owner/size choice.

- **Export v3, redefined** (unreleased before this, so still
  `schema_version` 3; the planner changes in step). Top level:
  `schema_version, generated_at, cards, next_up, completed, calendar`.
  `cards` is a list, possibly empty, of `{id, owner, name, size,
  squares}`; no `title`. Validation: the id is 1-64 of `[A-Za-z0-9_-]`
  and opaque (no owner/size check), ids are unique, the name is a string
  that isn't blank, the owner is one of the five, the size is 3/4/5, and
  the squares are as §33. A completed square names its `card` (and
  `card_name`); that card must be in `cards` with the square's owner.
  Anything else is an unusable export: stub + log, escalating (§31).
- **Config.** `bingo_card`: a card id or null (default null), validated
  by the id pattern; the API refuses anything else, and a bad value on
  disk falls back to null with a warning. Old `bingo_owner`/`bingo_size`
  keys are ignored on load and drop out at the next save. Meta records
  `bingo_card` as before, so a new pick re-renders at the next wake.
- **Drawing.** The chosen card, its name as the title (cut with an
  ellipsis when it would run into the tag or the count) and its owner's
  tag. No card chosen, or a chosen card the export lacks (deleted on the
  planner), draws the stub's labelled 4x4 "Example card"; only the
  missing choice logs a warning, since no choice is a normal state.
- **Pane.** While Bingo is the screen: the person row (Matt, Kass,
  Together, Jeremy, Krista), then that person's cards as buttons
  labelled "Name · 5x5", selected by fill (aria-pressed) like the screen
  buttons. The person row is a filter, never saved; it starts on the
  chosen card's owner (Matt with none). A person without cards reads
  "No cards — make one on planner.bix.computer". A note says when the
  example card is showing: no usable export (with why) or no card picked.
  The cards come from `GET /api/planner-cards` (`{cards: [{id, owner,
  name, size}], problem}`), fetched with the state poll while Bingo is
  up; its failures don't count towards the render's failure run, which
  logs the same problem itself.

## 34. The pane chooses the bingo card; planner export v3 (2026-12-01)
The planner site no longer says what the Inkplate shows: the Inkplate's
own pane decides. The export moved to `schema_version` 3, which is v2
without the top-level `view` and `bingo_card`; the panel reads only v3
(a v2 file is unusable, stub + log, §31), so the two deploy together.

- **Pane.** The screen switcher is Dashboard / Daily / Bingo. The
  "Planner" choice, which drew whatever the export's `view` asked for
  (§31), is gone, and with it `screens.drawn_screen` and meta's `drawn`.
  (Superseded by §35.) While Bingo is the screen, the pane shows a card
  picker: one row of segmented buttons for whose card (Matt, Kass,
  Together, Jeremy, Krista) and one for its size (3x3, 4x4, 5x5),
  selected like the screen buttons.
- **(Superseded by §35.) Config.** `bingo_owner` (one of the five) and `bingo_size` (3, 4 or 5,
  an int) in `config.json`, default Matt's 4x4. The API refuses anything
  else; a bad value on disk falls back to the default with a warning.
  The renderer records the card as `bingo_card` in `meta.json` while the
  screen is bingo (null otherwise), and `ensure_fresh` treats a new
  choice like a screen change.
- **Old config.** A saved `screen: "planner"` loads as `daily`: that is
  what it drew without an export or a bingo view, and the household
  hung it for the todos.
- **(Superseded by §35.) A card the export lacks** (the planner normally writes all fifteen)
  is unusable data like any other: a logged warning, escalating as §31,
  and the stub's example card in the chosen owner and size, labelled
  "Example data". The stub's cards are the top-left 3x3, 4x4 or 5x5 of
  one made-up 5x5.

## 33. Planner export v2: five card owners, three card sizes (2026-11-30)
The planner's export moved to `schema_version` 2, and the panel reads only
v2. A v1 file is unusable (stub + log, §31): the two deploy together.

- **Owners.** Jeremy (`jeremy`, tag J) and Krista (`krista`, tag KR) join
  Matt, Kass and Together. They own bingo cards but never todos, so
  `next_up` and todo items stay matt/kass/together, and the daily list's
  open rows stay M, K, MK. (Open rows superseded by §36: a card's squares
  can be anyone's todos.) Their done squares do reach the daily list's
  done rows, so the tags are drawn there too.
- **Sizes.** Each owner has a 3x3, 4x4 and 5x5 card (15). A card's id is
  `<owner>-<size>`, and `bingo_card` names one. Validation: size is 3, 4
  or 5; the id matches owner and size; exactly size² squares, one per cell;
  an empty square (summary "") is allowed but can't be done; a completed
  square's `card` is one of its owner's cards.
- **Drawing.** The grid is size x size between the same margins. Padding
  and the type range scale per size (`BINGO_PAD`, `BINGO_TEXT_PX`). A
  landscape 5x5's cells are short (about 300 x 190), so its dobber is a
  little fuller (0.47 of the short side, not 0.44) and its floor 18 px,
  not 20: that keeps a done one-word summary like "Photography" inside the
  disc, which 20 px over-ran onto the rim. An empty square is an empty
  cell.
- **Tag colours.** Of the six inks, blue, red and yellow were taken; green
  and black were left. J is green and KR is black. KR shares a letter with
  K (red), and red against green is the pair Matt can't tell apart, so KR
  takes black, which differs from every other tag in lightness. J against
  K is then the one red/green pair, and its letters differ. Both stay
  outline boxes with a black letter. Green and black hold a thin line, so
  neither gets yellow's black outer edge.

## 32. A photo from Immich under the print (2026-11-23)
(Its place and the pair layout superseded by §38; the source, choosing,
failure and foot rules still hold.) The portrait daily view hangs a second polaroid on the same twine: one
photo a day from the household's Immich, under the animal print, per the
mockup Matt approved (two cards on one string). Landscape is unchanged.

- **Source.** Immich's API (`IMMICH_URL`, default
  `http://immich-server:2283/api`) with a read-only key
  (`IMMICH_FRAME_API_KEY`, header `x-api-key`). The key lacks `user.read`,
  so nothing calls `/users/me`. Without the key the photo slot is off, with
  one warning per process.
- **Choosing.** Once per local day (container TZ, §11): `POST
  /search/random` for 50 images with EXIF taken in the last 18 calendar
  months (`takenAfter`). Checked live against Immich v3.4.2 on
  2026-11-23: the endpoint exists and returns assets with `exifInfo`.
  **Junk filter:** an asset needs a camera `make`, a file name not
  starting `Screenshot`, and a `thumbhash`. Immich was still importing,
  and 29 of 50 random assets had no thumbhash; each of those 404'd on its
  preview. The first survivor is taken. If the window has none, the search
  is repeated without a date, so older photos fill in. A preview that
  still 404s moves on to the next survivor, up to 5.
- **What is kept.** The pick (asset id, local date taken from
  `localDateTime`, city/state/country, size) goes to `cache/photo.json`.
  Its preview (`/assets/{id}/thumbnail?size=preview`, 1440 px on the short
  side) goes to `cache/photo/<id>.jpg`. The newest 3 previews are kept.
  Every render that day uses the stored pick, so the content hash stays
  put all day. The pick is random, but it is chosen only once a day.
- **Orientation.** Immich's previews are already upright with the EXIF tag
  stripped. This was checked on orientation 6 and 8 originals: the preview
  is portrait, matching the asset's width and height, which are already
  turned. Immich's `exifImageWidth/Height` are the sensor's and are not.
  `exif_transpose` is still applied, and does nothing without a tag.
- **Failure.** If Immich is down or errors, or there is no photo at all,
  the last good pick stays up, even one from an earlier day. A warning is
  logged and a pane event added once per attempt, and the next attempt
  waits `PHOTO_RETRY_S` (an hour) rather than retrying every render. With
  no pick ever, the page is exactly the single-print page of §30. With no
  print but a photo, the photo hangs alone.
- **The foot says where and when**, in a marker hand: the place large
  (36 px, shrinking to 28 to fit), with the date taken under it at 27 px,
  "Portland, Oregon" / "19 Aug 2026". The place is the city, then the
  state if there is one and it differs from the city, else the country. A
  missing clause is dropped, never "Unknown", and the remaining one is
  drawn alone at the larger size. A place too long at 28 px drops its
  region ("Brooklyn Bridge, New York" becomes "Brooklyn Bridge"). The
  photo card's foot is 108 px; the print's stays 80 px and blank.
- **The pair** follows the mockup's `sizePair`. Both photos are as wide
  as allowed (500 px) and stacked from 30 px under the caption to y 1000
  (and 30 px above the list), leaving room for the tilted corners. If the
  pair doesn't fit, the second card tucks up to 30 px under the first.
  Then the taller photo is cut down to the other's height (a level cap),
  then both shrink. The print is tilted −1.5° and the photo +1.8°, offset
  6 px either side of x 900, or 22 px when tucked. The first card is drawn
  over the second and may cover only its top border. Because the opposite
  tilts bring the edges closer at one end, the tuck is cut back until the
  first card's bottom edge clears the second's photo along their shared
  width (about 18 px in practice, not the full 30). The twine runs from the
  top border into the print's top hole, out of its bottom hole into the
  photo's top hole (hidden when tucked), and out of the photo's bottom
  hole, fading into the list. Knots sit at the visible holes. Nothing is
  random, so the frame is stable all day.
- **Font.** Caveat (SIL OFL 1.1, from google/fonts `ofl/caveat/`), vendored
  as `fonts/Caveat-Variable.ttf` with `Caveat-OFL.txt`. Its named instances
  are only Regular and Bold, so the weight is set on its axis: 600 for the
  place and 500 for the date.
- **Deployment** (bix-infra, not this repo): the inkplate container joins
  the `immich-api` network and gets `IMMICH_URL` and `IMMICH_FRAME_API_KEY`
  from `bix-infra/.env`.

## 31. Real planner data, a bingo screen, and a Planner choice (2026-11-23)
The planner service now exists and writes `inkplate.json` (schema_version
1); the panel reads it read-only (`planner_source.py`, which holds the
mapping and validation rules) and never reads the planner's database.

- **Daily todos are real; events aren't yet** (events superseded by §37). Done items are dated by
  their local day (§11), so something ticked at 23:30 here is that day,
  not tomorrow's UTC date. The export's calendar is empty until the
  calendar feed exists, so the events stay the stub's and the footer says
  "Example events".
- **Strict schema, soft failure.** Any export that doesn't match the
  schema draws the whole stub with "Example data" and logs, escalating as
  fetches do (§23). A wall that shows example data with a log line beats
  a half-drawn page from a half-understood file, and a render never fails
  because of the planner.
- **Offline marker.** The planner rewrites hourly, so an export older than
  `PLANNER_STALE_S` (twice that) still draws, but says "Planner offline
  since HH:MM" beside an outlined triangle with "!": a shape and words,
  never colour alone. The time is the export's own `generated_at`, never
  the render's, so the frame doesn't change render to render (§6).
- **(Superseded by §34.) `bingo` screen.** The card the planner's `bingo_card` names, in the
  daily screen's manner (Michroma, regular weight, hairline grid, the
  owner's outline tag, "n / 16"). A done square gets a dobber, a stippled
  disc with a solid rim: the disc is the signal, red only its ink. Done
  summaries stay inside the disc, a two-word one a word per line, and
  every summary keeps clear of the rules. Sizes are the `BINGO_*`
  constants. Denser stipple read as a filled disc and crowded the text;
  sparser read as pink. Rendering undithered (nearest colour) was tried
  and rejected: the stipple is pure ink, so Floyd-Steinberg keeps it.
- **(Superseded by §34.) The pane's third choice, Planner,** draws whichever screen the
  export's `view` asks for (daily without an export).
  `screens.drawn_screen` resolves it; the renderer records the result as
  `drawn` in `meta.json`, and `ensure_fresh` treats a change of it like a
  screen change, so a flip shows at the device's next wake, not the next
  slot. Daily now shows the real todos too. Dashboard is unchanged.

## 30. The portrait daily screen: a polaroid on twine (2026-11-23)
(Layout superseded by §38; placement below still holds.) The portrait daily view is relaid from a mockup Matt approved. Landscape
is unchanged.

- **The week fills the left half**, from the top margin to just above the
  "Example data" footer, in larger type (date 56 px bold, time and title
  28 px, 50 px lines, 50x34 tags; `CAL_TALL`, against the landscape's
  `CAL_COMPACT`). Spare height is shared out as equal gaps between days.
  Long titles wrap to two lines inside the column (the second cut with an
  ellipsis) instead of running on over the print. Every §26 rule holds;
  when the week can't fit, titles go back to one line first, then days are
  squeezed to "+N more".
- **The todo list sits at the bottom right**, hanging from the bottom
  margin, same rows, tags and faded/struck done items as before.
- **The caption** stays top right; nothing lies under it, so no
  lightened patch.
- **The print hangs between them as a polaroid on twine**, shown whole:
  the plate as standardised (`_prep_plate`, after its per-image rotation),
  cut to its subject with about `HERO_CONTEXT` of sheet around it, at its
  own shape, with no crop and no zoom. A white card (2 px dark outline,
  20 px sides, 34 px top, 80 px blank foot, soft shadow) tilted 1.5°
  anticlockwise, centred at x 900. The photo is at most 500 px wide and
  shrinks uniformly so the tilted card fits between 30 px under the
  caption and y 1000 (and 30 px above the list). Punched holes near the
  top and bottom edges take the twine: in from over the top border at
  x 650, left of the right-aligned caption, curving into the top hole; out
  of the bottom hole towards the list, faded out before the list's top. The
  twine is drawn supersampled on its own layer and composited over the
  card. A plate that can't be read draws no card and no twine (and no
  caption), with a warning in the log; never a placeholder.

**Placement no longer applies to the portrait daily view.** The polaroid
shows the whole plate, so there is nothing to move or zoom. The `daily`
art layout (§25, §29) now exists in landscape only: `panel_layout` returns
None for the daily screen in portrait, the pane's preview and the review
page show that page without dragging (`/api/state` `art_layout` and the
review's `layouts.daily` are null), `/api/page-layers` refuses it (400),
`/api/page-preview.png` leaves out `X-Layout` and `X-Art-Box`, and
`/api/placement` without a layout refuses rather than saving one that
doesn't show. Saved `daily` placements are kept: they still apply to the
landscape daily view, and `/api/placement` with `layout: "daily"` still
saves one. The dashboard layouts keep their drag.

## 29. Drag the print on the page itself (2026-11-22)
"The adjustment options need to be a grab and drag option from the panel
itself, not the sidepanel with delayed update." The pane's **Adjust** side
control is gone, and with it the render-on-release path: every drag used to
ask the server for a full dithered render before anything moved, and the
pane's control showed the art box alone, away from the page.

Now the pane's panel preview and the review page's page preview are what
you drag. One finger or the pointer moves the print; two fingers pinch it;
ctrl/cmd + scroll (a trackpad pinch) resizes it, as does a plain scroll on
the review page, which never scrolls itself; *Smaller* / *Larger*, the
arrow keys and + / - do the same for anyone who can't drag. While a finger
is down nothing is asked of the server: `/api/page-layers` has already
split the page in two (`screens.page_layers`), and the browser moves one
over the other.

- **The page, lifted off the art.** The screen is drawn twice by its own
  code with the art box filled white, then black, instead of the art
  (`_ART_FILL`, a context variable `_draw_art` honours). Where the two
  differ by d, what was drawn over the art has alpha 255 - d and the
  black-filled colour over that alpha (`_unblend`), so halos, the
  lightened patches under captions and text running over the print come
  out as a transparent overlay, and stay readable over the moving print.
- **The plate, unclipped.** `_draw_art` now returns how it fitted the plate
  (`ArtGeom`: sheet, subject box, automatic scale and origin), and
  `_art_layer` redraws it at the saved placement through the same
  `_placed_centre` `_place` uses, as far beyond the box as a drag can bring
  into view, its own edges faded as the mode fades them. The box's inner
  sides get the rest of the fades as CSS masks (`box_fades`).
- **What you see is what saves.** The browser clamps a draft exactly as
  the server does (`PLACEMENT_SHIFT`, `PLACEMENT_SCALE`, the subject's
  centre kept inside the box, relative to the automatic fit's centre the
  layers report). Paper, the plate clipped to the box and the page over it
  compose to the full render (pinned by a test), in the panel
  simulation's tones (`palette.simulate_tones`, an affine fit from the
  inks to `PANEL_SIM_PALETTE`), so the hand-over to the dithered picture
  is only the dither. The fades are the one approximation: the server
  fades the clipped art's edges, the live view the plate's and the box's.
- **Release saves** (`/api/placement`, unchanged; keys, buttons and the
  wheel after a 500 ms pause), the status reads Saving… / Saved / Save
  failed and why, then the real picture (the panel render on the pane,
  `/api/page-preview.png` on the review page) and fresh layers load in the
  background and replace the live view. Next/Previous still wait for the
  save.

Removed: `/api/animal-preview.png` and `screens.art_preview` (the art box
alone), the draft `x`/`y`/`scale` parameters of `/api/page-preview.png`
(it now draws the saved placement), and the Adjust button. The layers are
about a megabyte of WebP and take under a second, fetched once per print
and after each save.

## 28. The review page is a queue on the whole page (2026-11-22)
"The reviewing page needs to show it in the context of the page it will be
displayed in, including the blurb and the other content … it's just a queue
of the whole list. When moving to the next one, the current one is saved."
The card list (7/14/28-day picker, *Hide reviewed*, *Mark (not) reviewed*)
is gone. `/review` is now one print at a time over the next `REVIEW_DAYS`
(28) days, opening at `start`, the first print not reviewed yet (a day
still fetching counts as not reviewed; a day with no print is passed over).

The picture is the whole page: `/api/page-preview.png` draws the screen
(dashboard or daily, a switch on the page, defaulting to the panel's) at
the panel's current orientation through the screens' own code
(`screens.page_preview`, which hands the print to `_dashboard` / `_daily`
in place of today's), with today's cached weather and snow, or the daily
view's labelled example data, dithered and simulated like the wall. It
reports the art box as shares of the page (`X-Art-Box`), and
`placement.js` lays a box over the picture there: a drag inside it moves
the print, by shares of that box, exactly as the pane's Adjust does on the
art box alone (the pane is the same code with the box as the whole
picture). The placement is for the art layout the shown screen uses, so
the switch also switches which placement is edited. The page fits the
viewport and never scrolls; controls sit below it on a phone and beside it
above 900 px.

*Previous* and *Next* first let any pending save finish (a failed save
stops the move and says so), then mark the print reviewed. There is no
un-review: nothing used it once moving on is what marks a print. Unchanged:
autosave on release, Rotate, Veto (asks first), the background fetch with
a "Fetching…" wait for a day not fetched yet.

## 27. Full bleed on the dashboard (2026-11-22)
"Remove the fade of the image on the borders of the displays — it can be
full opacity up to the edge of the display, full bleed!" Every art layout
now follows the daily screen's rule (§26), in one mask (`_art_mask`): a side
of the print that lies on the panel's border is opaque right up to it; every
other side still fades, over the same fixed panel widths as before, because
there the print meets other content (the hero's weather band, the stack's
weather above it, the landscape weather and caption). To let prints reach
the border, the hero's art box now runs to the top, left and right borders
(it kept a 40 px `HERO_MARGIN` before; the caption still keeps it), and a
covering plate (a scene) in the landscape and stack layouts fills its box
exactly instead of being pushed `ART_BLEED` right, which left a faded strip
on the stack's left border. A contained figure still bleeds `ART_BLEED` off
the right as before. With the art opaque at the bottom border, the landscape
and stack snow report gets the hero's lightened patch under it
(`_fade_behind`) wherever it lands on the art.

Saved placements stay valid (they are relative to the art box), but a
hero placement made before this sits slightly differently, because its box
grew by the old margin on three sides.

## 26. The daily screen, on example data (2026-11-21)
A second real screen, `daily`, switched from the top of the pane
(Dashboard / Daily; the old Screen dropdown now only picks test patterns).
Portrait: this week's calendar (Monday to Sunday, local date per §11) and
one todo list on the left, the daily print on the right half. The print is
full bleed: every plate covers its box, a figure too, cropped around its
ink centroid. Unlike the dashboard (§24) this deliberately cuts ink: the
print reads as a picture filling its half, not a specimen on a sheet, and
Adjust can move or shrink it. Its only fade is on the box's inner left
edge, where it meets the calendar. Event titles may run on over the print
but stop short of its caption. Landscape keeps the print to the right
third with the list beside the calendar. The print has one art layout,
`daily`, for both orientations; `panel_layout` returns it whenever the
daily screen is up, so Adjust and the review page place the right thing,
previewed at the panel's current orientation.

Calm over emphasis (2026-11-22): text is regular weight except the date
numbers and the animal's name; the todo list has no rules between rows.
Owner tags are outline-only boxes in the owner's colour (blue M, red K,
yellow MK) with a black letter, always shown, never colour alone; yellow
is too pale to hold a thin line by itself, so its box also gets a
one-pixel black outer edge. Each date number's top is level with the cap
height of its day's first line.

**Today** is shown by fading what came before it: days before today are
drawn in `DAILY_FADED`, a light grey (110), with tags at half line weight.
It dithers to a stipple dense enough that the letterforms hold; lighter
greys (130-150) broke strokes into dotted lines, darker (90) barely read
as different. Today and later are full strength. The yellow bar this
replaced read as loud. A **done** todo gets the same faded treatment plus
a strike-through of its text and date, since outlined tags no longer mark
it.

**The calendar and list are example data** (superseded by §31 for the
list, §37 for the calendar). The shared calendar feed and
the planner service don't exist yet; `planner_stub.py` returns made-up
events and todos shaped like their future data, generated relative to the
current week, and the screen prints "Example data" along the bottom while
it is in use. Replace the stub with the real sources, keeping the shape.
The contract they must meet: events are per-day occurrences in local time;
the adapter expands multi-day and overnight events into one entry per day;
end times are dropped.

## 25. Per-image placement and a review page (2026-11-21)
The automatic crop gets most plates right but not all (a mount card, a
figure that wants to sit lower). **Placement** is a per-image correction,
**kept per layout**: config `image_placements[file][layout] = {x, y,
scale}`, where `layout` is the art box it was made in (`landscape`, `hero`,
`stack`: `screens.ART_LAYOUTS`). A nudge that suits the hero's centred box
is wrong for a bleed, so each art box keeps its own; the key is a plain
string the caller of `art_box`/`_draw_art` names, so a later screen (the
planner) adds its own. It is applied *after* the automatic trim/crop/fit,
inside the same art box (`screens._place`). Stored values are capped and the
drawn subject centre is kept inside the box, so a print can't leave its
area. No entry for the layout being drawn means the automatic fit, pixel for
pixel. Malformed entries are dropped on load (nothing was deployed with the
earlier one-placement-per-image shape, so there is no migration).

The pane's **Adjust** (replaced by dragging on the preview, §29) and the
**review page** (`/review`) share
`static/placement.js` and adjust the placement for the layout the panel is
using now (named under the control). Saving is automatic: a released drag
or slider saves, arrow-key nudges save after a 500 ms pause, *Reset to
automatic* saves at once; the status reads Saving… / Saved / the error. Its
picture is always a server render (`/api/animal-preview.png?layout=…`: the
dashboard's own `art_box` + `_draw_art`, dithered to the six inks), never a
CSS imitation — CSS only nudges the last render while a finger is down.

The review page lists the coming days' prints (28 since §28). They come from the same
slots (`slot_for`) and the same selection (`datasources._resolve`) as the
panel; upcoming slots are fetched into `cache/upcoming/<slot>.*`, never over
the panel's own `animal.*`. `/api/review` answers at once from that cache and
fetches missing slots in the background (a cold fetch of a fortnight can outlast
Cloudflare's 100 s timeout); the page re-polls while any are pending.

**When its day comes, the panel takes the upcoming print only if Matt
touched it** — marked it reviewed, or saved a placement or rotation for it —
and the slot still maps to that animal. So what was reviewed is what hangs
even if Commons changes in between, but an untouched upcoming print is resolved afresh, so selection-filter fixes made meanwhile still
apply to it. `reviewed_images` in config records what has been worked
through. Old placements and reviewed marks are not pruned: one short entry
per image, a few hundred a year at most.

## 24. Bad plates and a beheaded lark: tighter validation, no-cut zoom (2026-10-25)

Matt reported a run of bad images and a poorly cut top. Nothing recorded which
file was shown on which day, so the fortnight 10-13…10-25 was replayed against
live Commons (deterministic slots; search results drift, so this is a close
reconstruction, not a record). Six of thirteen were wrong:

| Day | Shown as | Actually | Why it passed |
|---|---|---|---|
| 10-17 | colugo | IZ sheet, half of it a skeleton sketch | no hint anywhere in the metadata — veto it |
| 10-18 | hyrax | a skull on a plinth (Buffon) | anatomy only in description/categories |
| 10-19 | turkey | "The Turkey Buzzard" (Catesby) — a vulture | common name matched as a whole word |
| 10-20 | pheasant | Audubon's ruffed grouse, "Vulgo Pheasant" | same, and Audubon drew no pheasants |
| 10-23 | dove | a 2023 wildlife photo | full-text "John Gould dove"; modern-photo fallback took it |
| 10-25 am | nightingale | a photo of Florence Nightingale (Hering, 1858) | full-text "John Gould nightingale" (cycled away at 09:56) |
| 10-25 | lark | Catesby's "large Lark" — the eastern meadowlark | *Alauda magna* in the title; Catesby drew no larks |

The vetoed `Quail 4.jpg` (10-22) was the Aerosport Quail, a light aircraft.

**Validation added** (`_try_collection` / `get_animal`):
- **Corpus evidence.** Each collection has an `evidence` regex that the
  title, description, categories, artist or credit must match. Kills the
  aircraft and the dove photo; the modern-photo fallback still works for real
  photographs *of a plate*, which name the book.
- **Anatomy in the description and categories**, not just the title, plus
  "skull".
- **Namesakes by taxon.** A file matched only by the common name is rejected
  when its Commons `<taxon> (illustrations)` categories name a different
  genus. A Latin match is exempt: period genera often differ from Commons'
  modern ones (our colugo is *Galeopithecus*, Commons files it under
  *Galeopterus*), so the check would throw out right answers.
- **New World corpora.** Catesby and Audubon are `new_world`; an animal whose
  native range names only Old World places (`_could_be_new_world`) is never
  looked for there. Vague ranges ("worldwide", "coastal seas") stay eligible.
- **Known namesakes** (`NAMESAKES`, common name → title regex) for the
  traps no rule can tell apart: "Squilla mantis" (mantis shrimp) has the same
  shape as "Phascolomys wombat" (the wombat, period genus), so a general
  "common name as another genus's epithet" rule was tried and dropped — it
  lost the wombat and "Alpine marmot". Listed: mantis, lion (Buffon's
  "Chien lion" lap dog), buzzard (Catesby's *Buteo … Gallinae Pavonis*, the
  turkey vulture), magpie (Audubon's "Columbia Magpie or Jay", *Pica
  bullockii* to him, the Mexican black-throated magpie-jay — shown
  2026-10-26).
- **NYPL book shots ranked last.** NYPL's Audubon files are photos of the open
  book with a Kodak colour bar; the subject crop locked onto the bar and the
  page edges (2026-10-26). Files titled "(NYPL …" or credited "Scan by …" sort
  after real plate scans, like modern photos, and "Scan by NYPL" is never
  printed as the artist — the corpus's artist is credited instead.
- **Faint or blank downloads** (`_too_faint`): ink coverage of the subject box,
  measured with the renderer's own `_prep_plate`/`_ink_mask`. Five blank scans
  and pencil sketches in the sweep measured 0.2–3.3%, the faintest real plate
  20%, so `FAINT_INK` = 5%. A faint pick falls to the next file in the pool
  (up to `FAINT_RETRIES` downloads), then to the next collection.
- **Each pick is logged** (`animal for <day>: <common> via <coll>: <file>`)
  so the next "that was a bad one" can be traced without a replay.
- **Dutch anatomy tokens** IZ uses: kaak (jaw), snavel (beak), tanden,
  hoorns, baarmoeder, geslachtsorganen, maag, darmen, hersenen.

**Sweep** (old rules vs new over the next 227 days = every animal once,
Commons responses shared): 64 picks change; all 227 still resolve. Among the
old picks the new rules remove: a photo of financier Jay Gould (jay — the
first Gould evidence regex, a bare `\bGould\b`, let him in; it now needs
"John Gould", "(Gould)", "GouldBirds…" or Richter), a painting "Tom Roberts at
Curlew Camp", "Longhorn Spanish cattle" (bustard), a hornbill beak
(rhinoceros), Catesby's Carolina parakeet as the African grey, Audubon's
meadowlark as lark and as starling, a "Nightingale letter", wildlife photos
(penguin, oriole, lynx), a buffalo's genitals and the lap dog. Three ANIMALS
terms had only ever matched anatomy or namesakes and were changed to the name
the corpus files them under: lion `Panthera leo` → **Felis leo**, buffalo
`Bubalus` → **Bos bubalis**, alligator `Alligator` → **Crocodilus lucius**.

Not caught: composite sheets like the colugo's (title, description and
categories all just name the species), and IZ pages that are mostly a
newspaper clipping (the sweep's aye-aye and pangolin). The per-image veto is
the answer.

**Crop.** `ART_ZOOM` scaled a figure 15% past its fit and cropped the
overflow around the ink centroid, on the claim that the overflow was paper.
It wasn't: the subject box keeps only 3% padding, and on the lark the rock
and plant outweigh the neck, so the whole overflow came off the top — with
the head. The zoom is now capped so the ink span (`_ink_span`) plus the hero
fade still fits, and the crop window is clamped so it never cuts ink. Most
plates fill their subject box, so in practice the lean-in is now small.
Tried and dropped: growing the subject box outward to follow thin parts (a
beak tip just under the run threshold) — it followed IZ mount cards and
pencil annotations and shrank those plates badly.

## 23. Only repeated fetch failures are reported (2026-10-16)

Open-Meteo 503'd once on 2026-10-15 and was fine on the next fetch, but each
blip logged a WARNING plus an error event and showed up as six error groups in
the nightly log review. `_cached_fetch` now keeps the run of consecutive
failures in the cache entry (so it survives restarts). A failure that still has
a cached copy to serve is logged at INFO, worded so the log compiler doesn't
flag it. The WARNING and pane event come at `REPEATED_FAILURES` (3) in a row, or
straight away when nothing is cached. A recovery after a reported run is logged
as an event.

## 22. Quote removed (2026-10-16)

The quote had been off by default since §21; Matt asked for it gone. `quotes.py`,
its tests, the `show_quote`/`vetoed_quotes` config keys (dropped on load from
an older `config.json`), the pane's quote card, *Next quote* and *Veto quote*,
and the `quote` targets of `/api/cycle` and `/api/veto` (now 400) are all
removed. The landscape art box keeps the quote-off geometry. §20g and §21
describe the feature as it was.

## 21. Rotation on the server, portrait layouts, quote off (2026-10-13)
**Rotation is a config value, not a firmware one.** The panel can hang
vertically (`rotation` = its clockwise turn from landscape: 0/90/180/270).
The screen is drawn upright at the swapped size (1200×1600), the three pane
previews stay upright, and only the device frame (`render/frame.png`) is
turned back to native 1600×1200 before it is saved. The device protocol is
untouched and the firmware never learns about orientation — which matters
because the sketch is unverified on hardware and every contract change is a
reflash. The frame is what gets hashed, so turning the panel bumps the
version and forces the redraw it needs. PIL's `rotate()` is anticlockwise;
turning the upright image by the panel's clockwise angle is the inverse the
frame needs (a `(0,0)` mark lands bottom-left in the frame for 90°, which is
where the native top-left corner goes when the panel turns clockwise).

**Two portrait arrangements, picked in the pane** (`portrait_layout`), so
they can be compared on the wall rather than argued about from mockups:
- *hero* (default — Matt picked it, and portrait is now the primary hanging,
  so `rotation` defaults to 90): the bottom third is the weather band
  (weather left; now-playing and the snow report right), the top two thirds
  are the art section. The plate is centred there on its **ink centroid**,
  not its bounding box (a heron is a big body under a thin neck; the eye
  centres the body), clamped inside the section. The long edge fades go: a
  36 px softening only. The caption sits top-right, on the art. Below, a
  **symmetric band** (the landscape weather block, left-aligned, read as
  cramped under a centred image): the temperature row centred; under it two
  grouped blocks hugging ±360 px of centre — the next two days on the left,
  sunrise over sunset on the right. The snow report is one centred row along
  the bottom border, its label with clear air above the glyphs. With snow
  off the band drops to the border and the art section grows by ~150 px.
  Anything laid over the art — caption, weather — is measured first and the
  art lightened under it with a feathered white patch (`_fade_behind`): fade
  the image for the text, not the whole edge.

**Now-playing is gone** (fetcher, config flag, fast render TTL, pane
checkbox). Matt will never use it on the wall; §18 stays as history.
- *stack*: the landscape arrangement folded — weather top-left, caption
  top-right, engraving across the lower two thirds, snow bottom-left over the
  art's faded edge. Kept as the alternative.

One portrait-specific rule: in a 1200 px-wide frame the weather's first row
(glyph · 21° · HIGH 28°) reaches x≈920, so the caption cannot share that row
as it does in landscape. It tucks under the HIGH temperature instead
(`PORTRAIT_CAPTION_TOP`). The first mockups had it colliding with the HIGH.

**Quote off by default, not removed** (`show_quote`). Matt wanted the clutter
gone; the fetcher, the no-repeat history, vetoes and the pane card stay so it
can come back with one checkbox. With it off the art box in landscape grows
from (560,150)–(1600,1150) to (440,140)–(1600,1200): a tall plate gains ~6%
height, a wide one ~11% width, and the engraving now runs to the bottom
border. The quote is not fetched while hidden, so Wikiquote sees no traffic.

Layout previews live in `docs/layouts/` — rendered with *synthetic* plates
(a hatched heron and crocodile drawn in code) because Commons was blocked
from the sandbox they were made in; they show placement, not real art.

## 20g. Standardising wildly different plates (tenth pass)
Plates arrive at 6× the spread in subject aspect ratio (0.26 for a seahorse,
1.53 for a crocodile), some are isolated figures on blank paper, some are
full-bleed landscapes, and most carry captions, marginalia and near-black
scan edges. Three separate faults were stacked on top of each other:

1. **The subject crop was silently failing on ~40% of plates.** It used an
   absolute bounding box of dark pixels, which any stray mark drags to the
   sheet edge; the >88% guard then rejected the crop and displayed the whole
   sheet. That, not size, is why the peacock looked small and faded early.
2. **The fade was computed in image space**, so 30% of a narrow plate and 30%
   of a wide one were different distances on the panel.
3. **No safe area**: the box was 1150px tall on a 1200px panel, so a portrait
   plate ran under the caption — the heron's head.

Fixed with the standard CMS pipeline (trim → smart crop → fixed box):
- `_trim_borders` strips near-solid dark scan edges *first*; they are denser
  than any figure, so a content search locks onto them otherwise (the
  crocodile came back as a black sliver until this existed).
- `_subject_box` uses **projection-profile analysis** — the figure is the
  densest contiguous band of ink on each axis, captions and marginalia are
  thin sparse ones. This is what an absolute bbox cannot distinguish. Verified
  on a 14-plate contact sheet; it also handles the two-figures-on-one-sheet
  case (macaw) by keeping both.
- A **fixed art box in panel coordinates** with the caption above and the
  talking point below. Figures are *contained* (never cut), scenes *cover*.
- The **fade is a fixed pixel width** on the panel, independent of the plate.
- `_paper_tone` estimates paper from the **75th percentile**, not the median:
  on a densely inked plate the median pixel is ink, which inverts the estimate.

Scene-vs-figure is decided by ink coverage, threshold set from measurement
rather than taste: single figures top out near 39% (a heron filling its
sheet), true scenes run 60%+ (a forest engraving), so the line sits at 50%.

## 20g. Questions retired for Wikiquote's quote of the day (tenth pass)
The curated questions never read well, even after the 20f rewrite, so the
talking point is now a real quote: Wikiquote's Quote of the Day, fetched
daily. The bank, its editor, question vetoes and cadence are gone.

**Attribution and date are the point.** A QOTD page gives only the text and
an author link, so each candidate is looked up on the author's page: it must
appear outside any Disputed / Misattributed / Attributed / "about" section,
and the citation under it (or the section heading) must yield a year. Work
title comes from the citation's italics or the section heading. Fail any of
that and the candidate is skipped — the panel never shows an unplaced quote.

**Fit before fetch.** `screens.quote_fits` wraps the text in the real font at
panel size; over three lines and it's skipped, never truncated. Measured at
1600×1200 always, so a small test render can't change the day's pick.

**No repeats.** Replacements come from seeded random archive dates strictly
before 2026-10-07 (the day this shipped), so a fallback can't be a quote the
live feed will serve later; a history of shown quotes catches Wikiquote's own
re-runs. A day that finds nothing backs off 30 min between sweeps.

## 20f. Question rewrite, and never print a placeholder (ninth pass)
**Questions** were rewritten to a house style now recorded at the top of
`questions.py`: casual and spoken, and where possible *taking a side and
inviting the reader to knock it down* ("X is true — convinced?") rather than
asking neutrally. The old set read like a seminar handout. Categories were
also rebalanced: ethics had drifted to 54 entries against politics' 18, so
ethics came up nearly half the time. Now 30 each, 120 total (~4 months
before anything repeats). Two tests guard this — one on the balance, one on
banned tone markers — because both problems creep back silently.

**Placeholders are never displayed.** A caption read "as depicted by Unknown
authorUnknown author, London" — two separate faults: Commons nests the
Artist field in markup that collapsed into a doubled string, and a large
share of plates are credited to "Unknown author" in the first place. Tags now
become spaces (not nothing) before collapsing whitespace, a doubled value is
halved, and — the general rule — **a field that names nobody prints nothing
at all**, never the word "Unknown". There is a deliberate distinction: an
*absent* Artist field falls back to the corpus attribution (a real fact about
where the plate came from), while a field that positively states the artist
is unknown drops the clause entirely rather than substituting a guess.

Layout: each day column now reads glyph → day name → temperatures, and the
first two columns are labelled TODAY and TOMORROW.

## 20e. Monochrome icons, 7.5% bleed, and crediting the original (eighth pass)
Icons are now drawn in a single ink (`ICON_INK`, black). Spectra has no greys,
so "grayscale" here means black — and coloured icons competed with the
engraving behind them. The artwork sits with its last 7.5% running off the
right border.

**Attribution bug found while checking whether any plates are in colour.**
Commons holds modern *photographs* of these plates (someone's shot of a
library book) next to the plate scans, and credits the photographer — so a
2011 Flickr user appeared in the caption as the 1840s illustrator. A
photograph is fine if it is well framed; the credit is what matters. So:
files whose `DateTimeOriginal` is 1900 or later are treated as
reproductions — still usable, and preferred *after* genuine plate scans, but
their Artist and date are ignored in favour of the collection's original
attribution. The caption always describes the work, never the digitiser.

**Are the plates in colour?** Measured, not assumed — sampling the inked
pixels (ignoring paper) across the corpuses: Audubon, Gould and Catesby are
hand-coloured and strongly so (channel spread 69–145), Iconographia Zoologica
is lightly tinted (≈50), Brehm is pure monochrome wood engraving (0). The
Spectra-6 palette renders the hand-coloured bird plates surprisingly well —
a Gould toucan keeps its orange bill.

## 20f. Lean into the plate; turn sideways scans; baboon → Papio (2026-10-13)
Three things Matt saw on the wall. **Whitespace:** the subject crop padded
6% and a contained figure then floated in whatever the box didn't share its
aspect with. The pad is 3% now, and `_draw_art` scales a figure past its fit
by `ART_ZOOM` (1.15) and crops the overflow around the ink centroid — the
cut is paper margin, and the fixed-width fades swallow the edge. Scenes
still cover. **Sideways plates** (a landscape figure bound into a portrait
book — the gorilla on a newspaper clipping): no automatic fix. The turn's
*direction* is the hard part and a wrong guess hangs the beast upside down,
which is worse than sideways; the pane gets a **Rotate ↻** button instead,
a quarter clockwise per click, stored per Commons file in config
`image_rotations` (like `vetoed_images`), applied before the crop so the
fades and the centroid see the plate upright. Four clicks bring it round and
the entry drops out of config. **"Baboon" that wasn't:** the Latin term was
the period *Cynocephalus*, which modern taxonomy gives to the colugo
(*Cynocephalus volans*), so a titled, perfectly genuine plate of a flying
lemur captioned itself a baboon — the title filter did its job, the term
lied. Now *Papio*. The remaining period names were read for the same drift;
*Harpyia* (harpy eagle) is also a moth genus and is the one to watch at the
next sweep. Could not run the live resolution sweep from this session
(Commons unreachable) — re-run it before trusting the baboon pool.

## 20e. Genus must lead the binomial; vetoes are per image (2026-10-09)
"Butterfly" (*Papilio*) showed a fish twice: the title match was a substring
test, so a genus-only term matched any *epithet* — *Pteraclis papilio* (a
fish), *Periophthalmus … ε Papilio* (a mudskipper), *Strombus papilio* (a
snail) — and "butterfly" matched butterflyfish. 216 of the 228 entries are
genus-only; a live sweep found impostor plates in 40 animals' pools (peacock
→ wrasse *Crenilabrus pavo*, turkey → snake *Acontias meleagris*, hawk moth
→ *Mandrillus sphinx*, porcupine → sea urchins…).

Now a one-word term must lead the file name, or appear capitalised with a
lowercase epithet after it; the common name must be a whole word. The
substring genus fallback is gone. Some genuine plates filed under old
binomials (*Canis vulpes*, *Camelopardalis giraffa*, *Rana bufo*) drop out
of their pools; every animal still resolves.

Re-swept all 228: seven no longer resolved. Moose → **Cervus alces**,
chamois → **Antilope rupicapra**, gazelle → **Antilope gazella** (genuine
plates under old binomials); shark → **Carcharias**, tropicbird →
**Phaeton** (period spelling), scorpion → **Buthus** — these had only ever
matched impostors (a flatworm, a hummingbird, a crab). **Dolphin removed**:
its only matches were a fish louse and a microbe, and no corpus has a titled
*Delphinus* plate. 227 entries, all verified.

The pane's veto now bans the **image** (its Commons file title, kept in
`vetoed_images`), not the animal — the animal is redrawn from another plate.
Vetoes are permanent; the restore chips and `/api/unveto` are gone.

## 20d. Weather Icons font replaces the hand-drawn set (seventh pass)
Swapped the drawn icons for **Weather Icons** by Erik Flowers (SIL OFL 1.1),
vendored in `fonts/` so the image builds offline. Bake-off findings that are
worth keeping:
- These are monochrome **line-art** glyphs, so they must be drawn *filled,
  never stroked-and-filled* — stroking line art doubles every outline and
  looks muddy. The one exception is yellow, which needs a thin black stroke
  to hold up on pale e-paper.
- Colour still carries meaning: yellow sun/lightning, blue for anything
  falling out of the sky, black for cloud and fog. White fills vanish on the
  paper ground — never use them for a glyph.
- The codepoints are Private Use Area. Write them as `chr(0xf00d)`; pasted
  literal PUA characters get silently stripped by some pipes (this cost a
  confusing blank render during the bake-off).

The font also supplies the sunrise/sunset glyphs, which replaced the drawn
ones — but they differ only by a chevron under the sun, invisible below about
70px, so that row is laid out from measured glyph widths at a deliberately
large size. The richer glyph set let `icon_kind` grow from 7 buckets to 11
(drizzle, showers, sleet and hail are now distinct from plain rain/snow).
All the hand-drawn shape machinery (`_union`, lobe tables, bolt polygons) is
gone — about 100 lines deleted.

## 20c. Icon redraw, centred weather stack, content cadences (sixth pass)
**Icons** were rebuilt after a visual bake-off (three style families rendered
dithered at panel scale, then two rounds of refinement — the sheets are
throwaway, the findings are these): the old set outlined every cloud puff
*separately*, so arcs crossed the inside of each cloud. Icons are now drawn
as a **union silhouette** (`_union`): the combined shape is painted black,
then the fill is painted on top, leaving one clean outline around the whole
form. Cloud uses four lobes — three read as a cloud, the small left one stops
it reading as a hill. The sun is a filled disc with *detached* rays; joined
thick rays read as a gear. `_weather_icon` now takes the Image as well as the
Draw, because mask-pasting needs the image itself.

**Layout:** the current temperature, °F line and sunrise/sunset row are each
centred on the three-day row below them (columns at 170/435/700 → centre
435), measured rather than hand-placed. Low is on the left and high on the
right in both units, everywhere.

**Content cadences:** `animal_period_days` / `question_period_days` (default
1, pane-editable) are independent of `refresh_minutes` — the panel still
redraws hourly so the temperature stays current, while the engraving and
question can hold for a week or a month. Implemented as a shared *content
slot* (`questions.slot_for` = ordinal // period + offset) that both widgets
key off; the animal cache is keyed by slot, so a long cadence also means one
Commons fetch per slot rather than per day.

## 20b. 228 animals, ocean-heavy, every entry API-verified (fifth pass)
The corpuses were never the limit — IZ alone is ~25k plates, and each animal
can resolve to a different plate in any of seven collections, so distinct
frames run to the thousands. The limit was our curated list, which needs a
trustworthy Latin term, native range and kind per entry to build the caption.
Grew it 85 → 228, with a large ocean section (paper nautilus, man o' war,
john dory, ratfish *Chimaera monstrosa*, sea slug, feather star, by-the-wind
sailor, moon jelly, lamprey, oyster, scallop, murex, triggerfish,
butterflyfish, pipefish, sea cucumber, crayfish, sea worm…).

**Every entry was validated against the live API**, not assumed: a sweep over
all 215 candidates found 9 that resolved nowhere. Three were 19th-century
naming drift (Harpia→**Harpyia**, Paradisaea→**Paradisea apoda**,
Thunnus→**Thynnus**); six had no plate under any name tried (whale, narwhal,
sperm whale, orca, sea otter, quetzal — the big cetaceans are simply absent
from these engraving corpuses) and were swapped for verified ocean species.
Re-verified after: 228/228 resolve. Re-run that sweep after editing `ANIMALS`.

**Bug fixed en route:** a genus-only title match let "Canis" label a jackal
as the wolf. A two-word Latin term now requires the full binomial in the
title, with no genus fallback — regression-tested both ways.

## 20. Minimal redesign (2026-09-17, third pass — per Matt's direction)
No header/location/date, no frames or dividers. The engraving becomes a soft
background: edge-faded (linear 100→0 over the outer 20% of every edge,
`_edge_fade_mask`) and anchored past the bottom-right corner so ~15% is cut
off. Caption (species · year · Iconographia Zoologica · University of
Amsterdam) top-right. The talking point runs along the bottom border, serif
italic, led by a red fleuron (❧ — drawn with DejaVu *Sans*; the Serif face
lacks the glyph). Display type is **Michroma**, the rage channel's caption
font, vendored from `rageagain_channel/fonts/` (OFL). Michroma's own `°`
renders as a clunky baseline "o", so `_deg()` draws degree marks as proper
rings. Sunrise/sunset use drawn sun-on-horizon glyphs. Text that can sit
over the artwork gets a white stroke halo so a dark plate never eats it.
