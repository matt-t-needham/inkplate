# CLAUDE.md — inkplate_dash

> See also: [README](README.md) · [DECISIONS](DECISIONS.md) (the why behind most odd-looking code; cited as §N in comments) · [docs/esp32-primer.md](docs/esp32-primer.md)

## Project overview

HTPC-side feeder for the Inkplate 13SPECTRA (13″ six-color e-paper, ESP32-S3,
1600×1200). Server renders → dithers → serves frames; the device is a dumb
poller that wakes, downloads a PNG, draws, reports telemetry, deep-sleeps.
**The device may not have arrived yet** — firmware is unverified on hardware;
`VERIFY-ON-ARRIVAL` comments in the sketch mark the risky calls.
Firmware Wi-Fi creds live in a gitignored `firmware/inkplate_dash/config.h`.

## Device protocol (firmware ↔ server contract)

`GET /api/display/meta`, `GET /api/display.png`, `POST /api/device/checkin`
(shapes in `main.py`). The device redraws only when `image_version` changes
(a redraw = ~20 s of flashing + battery). Changing any of these shapes means
reflashing the physical device — treat the contract as frozen once hardware is
in the field; extend additively. Rotation is server-side only: the frame the
device gets is always native 1600×1200.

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
- **Versioning is content-hash based**: `image_version` bumps only when the
  dithered pixels change. Don't put a minutes-precision clock on a screen — it
  would burn a 20 s panel refresh every render.
- "Push" is a version bump the device polls for; a deep-sleeping device is
  unreachable by design. Tethered mode (config flag) = fast polling for dev.
- Renders happen lazily on request (`ensure_fresh`); don't add a background
  render loop without a reason.
- Layout previews in `docs/layouts/` use synthetic plates; judge art placement
  from a real render via the pane.
- After editing `ANIMALS` in `datasources.py`, re-run a resolution sweep
  against the live Commons API (DECISIONS §20b, §20e).
- The INFO log line `animal for <day>: …` is the only record of what was on the wall.
- Tests never touch the network; stubs of `_get_bytes` must return a real image
  (`PLATE` in the tests), since fake bytes are rejected as unreadable.
- Battery level is shown in the pane only, deliberately never on the panel.

## Deployment

Port 3008: inkplate — binds 0.0.0.0 so the e-paper device can reach it over
the LAN (an exception to the suite's bind-narrowly rule); also tunnelled as
inkplate.bix.computer behind Cloudflare Access. The pane uses relative URLs
only, because it is served at both.

The daily photo needs the container on the `immich-api` network with
`IMMICH_URL` and `IMMICH_FRAME_API_KEY` (read-only key, from `bix-infra/.env`).
That is set up in bix-infra's compose file, not here; without the key the photo
slot is off. The planner's `inkplate.json` export is mounted read-only via
`INKPLATE_PLANNER_EXPORT`; unset → example data.
