# CLAUDE.md — inkplate_dash

> See also: [README](README.md) · [DECISIONS](DECISIONS.md) · [docs/esp32-primer.md](docs/esp32-primer.md)

## Project overview

HTPC-side feeder for the Inkplate 13SPECTRA (13″ six-color e-paper, ESP32-S3,
1600×1200). Server renders → dithers → serves frames; the device is a dumb
poller that wakes, downloads a PNG, draws, reports telemetry, deep-sleeps.
**The device may not have arrived yet** — firmware is unverified on hardware;
`VERIFY-ON-ARRIVAL` comments in the sketch mark the risky calls.

Module map:

| Module | Role |
|---|---|
| `main.py` | FastAPI app — control-pane API + device API. Renders via `asyncio.to_thread` under one lock |
| `config.py` | All tunables/env vars (`INKPLATE_DATA_DIR`, panel size, cadence bounds, `IMMICH_URL`/`IMMICH_FRAME_API_KEY` and the photo window/retry/keep, `INKPLATE_PLANNER_EXPORT`: the planner's `inkplate.json`, mounted read-only at `/planner-export/inkplate.json`; unset → example data) |
| `screens.py` | Screen registry: `(width, height) -> PIL RGB image`, add to `SCREENS` dict, appears in the pane automatically. Screens are size-agnostic and get `1200x1600` when the panel is rotated to portrait. `dashboard` is the real screen, built from shared widgets (`_draw_weather`, `_draw_caption`, `_draw_art`, `_snow_report`) laid out per orientation — landscape, or one of `PORTRAIT_LAYOUTS` chosen by config `portrait_layout` (`hero`, the default and the primary hanging: a centred composition — engraving centred on its ink centroid with a soft `HERO_FADE` edge — drawn with up to `HERO_CONTEXT` of sheet beyond the tight subject crop (`_prep_plate` → `_with_context`), so the fade lands on paper margin and only cuts the drawing where the box itself stops it (the weather band); its box runs to the top, left and right borders, where the art is opaque, caption overlaid top-right, then `_draw_weather_centred` (temperature row centred; forecast block left and sunrise-over-sunset block right, hugging ±`HERO_BAND_HALF`) and `_snow_foot` (one centred row along the bottom border); with snow off the band drops to the border and the art grows; anything laid over the art is measured first and the art lightened under it with a feathered white patch (`_fade_behind`); `stack`: info on top, engraving below). Minimal layout: weather top-left (left-aligned; today's *forecast* glyph + current °C with small °F + high, then sunrise/sunset, then the next two days by weekday abbreviation — never TODAY/TOMORROW), optional snow report (`_snow_report`: snowpack row, then a forecast-glyph row) bottom-left, daily engraving bleeding off the right, opaque wherever it reaches the panel border and faded only on inner edges (`_art_mask`, DECISIONS §27), caption top-right (name / native range / depiction each on their own line, wrapped at `CAPTION_WIDTH` so it clears the HIGH temperature; in portrait it tucks *under* the HIGH column at `PORTRAIT_CAPTION_TOP` because the weather's first row spans most of a 1200px frame). The art box runs to the bottom border (the daily quote that used to sit there was removed 2026-10-16 — DECISIONS §22). The snow block is labelled with `snow_location_name`. Plate standardisation: `_trim_borders` → `_subject_box` (**projection-profile analysis, not an absolute bbox** — one stray mark stretches a bbox to the whole sheet, which is how the crop used to fail silently) → white point via `_paper_tone` (75th percentile, not median: on a densely inked plate the median pixel *is* ink). Figures are contained in a fixed panel-space art box then leaned into by up to `ART_ZOOM`, **but only through paper**: the zoom is capped so the ink span (`_ink_span`, plus the hero fade) still fits, and the crop window, placed by ink centroid, is clamped so it never cuts ink (cutting around the centroid took the lark's head off — a heavy rock outweighs a thin neck; DECISIONS §24). Don't grow the subject box outward to chase thin parts — it follows mount cards and handwriting. Scenes cover the box, and the fade is a fixed pixel width so it never varies with plate size. A plate scanned sideways is turned by its per-image `rotation` (config `image_rotations`, pane **Rotate ↻**) before anything looks at it — there is no auto-detection, because the direction of the turn is a judgement the heuristics get wrong. Per-image placement and `art_box`: DECISIONS §25. `daily` (DECISIONS §26, §30): portrait — the week down the whole left half (`CAL_TALL`: larger type, days spread over the height, titles wrapped to two lines), todos bottom right, caption top right, and between them on one twine the print as a polaroid and under it the day's Immich photo (DECISIONS §32: `_polaroid_photo`/`_immich_photo` → `_draw_polaroids` → `_card_image` (+ `_write_foot`: place and date in Caveat, `_hand`) → `_hang` → `_draw_twine`; a pair is laid out by `_pair_layout`, the mockup's sizePair: the second card tucks under the first before either shrinks, and the tuck is cut back so the first never covers the second's photo; either card hangs alone when the other is missing, and with no photo the page is exactly the single-print page), each shown whole at its own shape, so it has no art layout and can't be dragged (`panel_layout` returns None); landscape — calendar + todos left, print right in its own `daily` art layout (the only place that layout and its placements apply). `bingo` (§31, §33, §34): the card chosen on the pane (config `bingo_owner`/`bingo_size`), 3x3/4x4/5x5 (`card["size"]`); `_dobber` stipple is pure ink, so it needs no special dither; the offline marker (`_stale_marker`: outlined triangle with "!" + words) sits above the footer on both planner screens. Fonts: Michroma display (`fonts/`, the rage channel font; use `_deg()` for degree marks — its own `°` is broken-looking), DejaVu Serif Italic for the caption. White stroke halos keep text legible over the art. Icons are Weather Icons font glyphs (`WI_GLYPHS`, `_weather_icon`/`_glyph`): draw them **filled, never stroked** (line art doubles), except yellow which gets a thin black stroke for contrast; reference codepoints as `chr(0xf00d)` — literal PUA characters get stripped in transit |
| `planner_stub.py` | **Example data**: the calendar events until the calendar feed exists (footer "Example events"), and the whole planner (todos and a synthetic bingo card in the chosen size, footer "Example data") when the export is missing or unusable or lacks the chosen card (DECISIONS §26, §31, §34) |
| `planner_source.py` | Reads and strictly validates the planner's `inkplate.json` (schema v3 only; `INKPLATE_PLANNER_EXPORT`) for the planner screens: `get_planner`, `get_bingo(today, owner, size)` (the card chosen on the pane: config `bingo_owner`/`bingo_size`; the export no longer says what the panel shows). Five card owners, sizes 3/4/5 (`OWNER_TAGS`, `TODO_OWNERS`, `SIZES`). Unusable → stub + log; stale → offline marker (DECISIONS §31, §33, §34) |
| `datasources.py` | External data with disk-backed TTL caches + stale-on-error. Weather: Open-Meteo keyed by lat/lon. Daily animal: `COLLECTIONS` registry of seven historical corpuses on Commons (IZ backstop + Gessner/Buffon/Brehm/Catesby/Audubon/Gould), daily rotation with fall-through; **only files whose title names the beast are accepted** (full-text matches lie) — a genus-only Latin term must *lead* the binomial and the common name must be a whole word, never a substring ("Papilio" caught the fish *Pteraclis papilio*; "butterfly" catches butterflyfish); vetoes are per Commons file (`vetoed_images`, keyed by the cached animal's `file`), never per animal; anatomy-plate filter (Dutch/French/English tokens, checked against title **and** description/categories — a skull is often titled just "Hyrax Buffon 1789"); every collection has an `evidence` regex the file's title/description/categories/artist/credit must match (the search is full-text: "John Gould quail" found an aircraft and a 2023 dove photo); a *common-name-only* title match is rejected when its Commons `(illustrations)` taxa name another genus ("The Turkey Buzzard" → Cathartes) — Latin matches skip that check, because period genera differ from Commons' modern ones; `new_world` corpora (Catesby, Audubon) are skipped for animals whose native range is Old World only (`_could_be_new_world`; their "large Lark" is the meadowlark); NYPL book photos (title "(NYPL …", Artist "Scan by …" — never credited as the artist) rank after plate scans, since their Kodak bar and page edges capture the crop; known namesakes no rule can separate are listed in `NAMESAKES` (a general "common name as another genus's epithet" rule loses *Phascolomys wombat*); a downloaded file whose subject box carries under `FAINT_INK` (5%) ink (`_too_faint`, using screens' own ink analysis — lazily imported, screens imports datasources) is skipped for the next in the pool; each pick is logged at INFO (`animal for <day>: …`) — the only record of what was on the wall (DECISIONS §24); upcoming animals for the review page: DECISIONS §25; test stubs of `_get_bytes` must return a real image (`PLATE` in the tests), since fake bytes are rejected as unreadable; `ANIMALS` is 227 (common, latin, native, kind) tuples, all verified to resolve against the live API — **re-run a resolution sweep after editing it** (see DECISIONS §20b, §20e); a two-word Latin term must match in full (genus alone mislabels: "Canis" catches jackals). A period genus that modern taxonomy has handed to a different beast is the other mislabel ("Cynocephalus" is the colugo now, so the baboon ran as a flying lemur) — prefer the genus the corpus files the animal under today. Credit always describes the original work: files dated 1900+ are modern photos of a plate (usable, but preferred *after* real scans) and their Artist/date are ignored in favour of the corpus attribution. **Never render a placeholder** — a field naming nobody drops its clause instead of printing "Unknown"; an *absent* Artist falls back to the corpus, an explicitly-unknown one does not. Snow: Open-Meteo at its own lat/lon (`get_snow`: modelled depth, 72 h snowfall, 3 days) — a grid-cell estimate, not the resort's reported base. Daily photo (`get_photo`, DECISIONS §32): Immich `POST /search/random` once per local day (last 18 months, else any date), junk filter `_camera_photo` (camera make, not `Screenshot…`, has a thumbhash, so a preview exists), pick + preview stored in `cache/photo.json` / `cache/photo/`, last good pick kept on failure with one warning per attempt and a `PHOTO_RETRY_S` wait; `photo_place` writes the place (city, then state if different, else country). Previews come upright from Immich. Tests monkeypatch `_get_json`/`_get_bytes` and `_immich_post`/`_immich_bytes` (conftest blanks `IMMICH_FRAME_API_KEY` for every test) — the suite never touches the network |
| `renderer.py` | Orchestration + disk cache (`data/render/{raw,dithered,panel,frame}.png` + `meta.json`); `ensure_fresh()` re-renders when the frame predates the current wake slot or the screen/rotation changed (including the pane's bingo card: meta records `bingo_card`) — slots run every `refresh_minutes` from a daily `refresh_anchor` (`slot_window`, DECISIONS §7) and `sleep_seconds` is the time to the next one; serves stale frame if a render fails. **Rotation lives here**: the screen is drawn upright at `upright_size(rotation)` and the three previews stay upright (what's on the wall); only `frame.png` — what the device downloads — is turned by `to_panel_frame`, so the firmware always gets native 1600×1200. `rotation` is the panel's clockwise turn from landscape (90 = portrait); PIL's `rotate()` is anticlockwise, which is exactly the inverse the frame needs |
| `palette.py` | Spectra-6 palettes + Floyd-Steinberg dither (Pillow C core). `DITHER_PALETTE` order = firmware color indexes — don't reorder |
| `state.py` | `config.json` (atomic writes; `rotation` ∈ `ROTATIONS`, `portrait_layout`, `image_rotations` {Commons file → 90/180/270}, `image_placements` {file → {art layout → placement}}, `reviewed_images`, `bingo_owner`/`bingo_size` validated here; an old `screen: "planner"` loads as `daily`; `mutate` for read-modify-write under the lock) + self-capping ndjson logs (`events`, `checkins`). Battery: `battery_percent` (Li-ion voltage curve) — shown in the pane only, deliberately never on the panel |
| `static/index.html` | Single-file control pane, Catppuccin Mocha, no build step. `review.html` (`/review`: a one-at-a-time queue of upcoming prints, each previewed on its whole page via `/api/page-preview.png` → `screens.page_preview`, which reuses the screens' own drawing; moving on saves and marks reviewed; DECISIONS §25, §28) and the pane's preview both use `placement.js`: the print is dragged and pinched live on the page itself over layers from `/api/page-layers` (`screens.page_layers`: the page lifted off the art by drawing it twice, art box white then black; the plate unclipped), clamped in the browser as the server clamps, saved on release, then the dithered picture swaps back in (DECISIONS §29). **Relative URLs only** — served at `:3008/` (LAN, device + pane) and `inkplate.bix.computer` (tunnel, behind Access) |
| `firmware/inkplate_dash/` | Arduino sketch + `config.h.example` (real `config.h` is gitignored — Wi-Fi creds) |

## Device protocol (firmware ↔ server contract)

- `GET /api/display/meta` → `{image_version, sleep_seconds, tethered}` — cheap
  version probe; the device redraws **only** when `image_version` differs from
  what it stored in RTC memory (a redraw = ~20 s of flashing + battery).
- `GET /api/display.png` → indexed PNG containing exactly the six palette
  colors; headers `X-Image-Version`, `X-Sleep-Seconds`.
- `POST /api/device/checkin` ← telemetry JSON; response repeats the meta so
  cadence/tethered changes propagate every wake.

Changing any of these shapes means reflashing the physical device — treat the
contract as frozen once hardware is in the field; extend additively.

## How to run / verify

```bash
.venv/bin/python -m pytest -q                       # offline tests, ~10s
docker build --target test .                        # what the deploy gate runs
# Deploy (from bix-infra/): docker compose build inkplate && docker compose up -d inkplate
```

## Gotchas

- **Container rebuild required for any change** (static/ is COPY'd, no mount).
- `data/` is a bind mount — config and renders survive rebuilds; deleting it
  resets to defaults harmlessly (and re-fetches today's animal/weather).
- **Versioning is content-hash based** (`renderer.render`): `image_version`
  bumps only when the dithered pixels change (or on force). Don't put a
  minutes-precision clock on a screen — it would defeat the whole mechanism
  and burn a 20s panel refresh every render.
- Rotating the panel is a server-side config change, never a firmware one:
  the device contract stays 1600×1200. A rotation change bumps the version
  (the frame hash changes) so the device redraws at its next wake.
- Layout previews rendered with synthetic plates live in `docs/layouts/`
  (Commons was unreachable where they were made); regenerate from a real
  render via the pane when judging art placement.
- "Push" is a version bump the device polls for; a deep-sleeping device is
  unreachable by design. Tethered mode (config flag) = fast polling for dev.
- The pane is LAN-only and unauthenticated on purpose; don't add it to the
  Cloudflare tunnel without putting Access in front.
- Renders happen lazily on request (`ensure_fresh`), so the first hit after a
  cadence window pays ~150 ms — fine; don't add a background render loop
  without a reason.

## Deployment

Port 3008: inkplate — binds 0.0.0.0 so the e-paper device can reach it over
the LAN (an exception to the suite's bind-narrowly rule); also tunnelled as inkplate.bix.computer behind Cloudflare Access.

The daily photo needs the container on the `immich-api` network with
`IMMICH_URL` (default `http://immich-server:2283/api`) and
`IMMICH_FRAME_API_KEY` (read-only key, from `bix-infra/.env`). That is set
up in bix-infra's compose file, not here; without the key the photo slot is off.
