# AI Studio Bridge

A localhost, OpenAI-compatible `/v1/chat/completions` endpoint. Each request is pasted into
Google AI Studio in a Camoufox browser window, the answer is read back, and it is returned
as a normal chat completion.

Limits for now: text only, one prompt at a time, each request starts a fresh AI Studio chat, and
the model is whichever one is selected in the browser window. `stream: true` is supported, but
AI Studio answers only when finished, so the full answer arrives as one streamed chunk.

## Setup

```bash
python3.12 -m venv .venv          # Python 3.12 (3.15 has a PyYAML problem with Camoufox)
source .venv/bin/active
python3 -m pip install -r requirements.txt
python3 -m camoufox fetch
```

For windows

```powershell
python.exe -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
python.exe -m pip install -r requirements.txt
python.exe -m camoufox fetch #not working on ARM 64
```

For ARM 64 with Camoufox
```py
#fetch_camoufox_amd64.py
#python.exe fetch_camoufox_amd64.py fetch
import platform
import runpy

# Force Camoufox to select the Windows x64 browser build.
platform.machine = lambda: "AMD64"

runpy.run_module("camoufox", run_name="__main__")
```

## Run

```bash
python3 -m studio_bridge
```

A Camoufox window opens. The first time, sign in to Google in that window. The profile is saved
in `.browser-profile/`, so later runs skip sign-in. Keep the window open while you use the bridge.

Settings come from `BRIDGE_*` environment variables (see `studio_bridge/config.py`), for example
`BRIDGE_PORT=8787`.

## Use

Base URL: `http://127.0.0.1:8787/v1`

```bash
curl http://127.0.0.1:8787/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"aistudio-web","messages":[{"role":"user","content":"Hello"}]}'
```

Any OpenAI-compatible client works. Set the base URL to the one above and any API key value.

Health check: `curl http://127.0.0.1:8787/health` returns `starting`, `ready`, or `error`.

## When AI Studio's page changes

Selectors live at the top of `studio_bridge/studio.py`. When a step fails, the bridge saves a
screenshot and HTML to `debug/` (gitignored, since it contains page content). Fix the selector
there.

## Files

- `studio_bridge/server.py`: HTTP API (FastAPI)
- `studio_bridge/worker.py`: one thread owns the browser and runs prompts in order
- `studio_bridge/studio.py`: Camoufox session, paste, send, wait, read answer
- `studio_bridge/prompt.py`: converts chat messages into the pasted text

## Myanmar (Burmese) text

Camoufox uses only its bundled fonts unless system font families are added, and those bundled
fonts cannot draw Burmese: the text shows as empty boxes with hex codes. The bridge therefore
passes Myanmar system fonts to the browser at launch. Defaults by platform (see
`studio_bridge/config.py`):

- macOS: Myanmar Sangam MN, Noto Sans Myanmar
- Windows: Myanmar Text, Myanmar Khyay
- Linux: Noto Sans Myanmar, Padauk

Each family must be installed on the machine. Override with `BRIDGE_FONTS="Family A,Family B"`.
Text paste and read-back were already byte-exact. The problem was rendering only.

## System instruction

`bridge.config.json` sets which saved AI Studio system instruction to use:

```json
{ "system_instruction": "novel" }
```

The value is the title of an instruction already saved in AI Studio's System instructions
dropdown. The bridge selects it before each prompt; it does not type text. If the title is not
in the dropdown, the request fails with the list of saved titles. Leave the value empty to skip
selection. Set `BRIDGE_CONFIG` to use another config file.
