"""Drives one Camoufox window signed in to Google AI Studio.

All methods must be called from the same thread (Playwright sync API). The
worker in `worker.py` owns that thread.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from camoufox.sync_api import Camoufox
from playwright.sync_api import BrowserContext, Locator, Page
from playwright.sync_api import Error as PlaywrightError

from .config import Settings

log = logging.getLogger("studio_bridge.studio")


def hide_dock_icon() -> None:
    """On macOS, stop this Python process from showing (and bouncing) a Dock icon.

    Uses the Objective-C runtime through ctypes, so no extra dependency is needed.
    Policy 1 = NSApplicationActivationPolicyAccessory. Failures are ignored.
    """
    if sys.platform != "darwin":
        return
    try:
        import ctypes
        import ctypes.util

        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("AppKit"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.restype = ctypes.c_void_p
        send = objc.objc_msgSend
        send.restype = ctypes.c_void_p
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        app = send(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
        send(app, objc.sel_registerName(b"setActivationPolicy:"), 1)
    except Exception:  # noqa: BLE001 - cosmetic, never block startup
        log.debug("Could not hide the Dock icon", exc_info=True)

# Selectors are tried in order; the first visible match wins. AI Studio's markup
# changes, so keep every AI Studio selector in this block.
PROMPT_BOX = [
    'textarea[aria-label="Enter a prompt"]',
    'textarea[aria-label="Start typing a prompt"]',
    "ms-prompt-input textarea",
    'textarea[placeholder*="prompt" i]',
    "textarea",
]
# System instructions: the inline field in Run settings, or the field in the panel it opens.
SYSTEM_BOX = [
    'textarea[aria-label="System instructions"]',
    'textarea[placeholder="Optional tone and style instructions for the model"]',
]
SYSTEM_CARD_TEXT = "System instructions"
SYSTEM_DROPDOWN_TEXT = "Create new instruction"
RUN_BUTTON = [
    "ms-run-button button.run-button",
    'ms-run-button button[type="submit"]',
    'button[aria-label="Run"]',
    "ms-run-button button",
]
STOP_BUTTON = [
    'button[aria-label="Stop"]',
    "ms-run-button button:has-text('Stop')",
]
MODEL_TURN = "ms-chat-turn:has([data-turn-role='Model'])"
ANY_TURN = "ms-chat-turn"
# Answer body inside a model turn. Headers, timestamps and feedback buttons are outside it.
# Chunks inside ms-thought-chunk are the model's thoughts, not the answer.
ANSWER_CHUNKS = "ms-text-chunk"
THOUGHT_CHUNK = "ms-thought-chunk"
# Error shown in place of an answer, e.g. "You've reached your rate limit. Please try again later."
MODEL_ERROR = ".model-error"
# Feedback buttons appear on a model turn only after it finished successfully.
TURN_DONE = 'button[aria-label="Good response"]'

POLL_S = 0.5
# Without a model turn (and nothing generating) for this long, the run failed silently.
NO_MODEL_TURN_S = 60.0
# An empty answer that stays empty this long while nothing is generating is returned as empty,
# even when the finished marker (TURN_DONE) is missing.
EMPTY_ANSWER_GRACE_S = 30.0


STALE_FONT_PREF = "font.system.whitelist"


def _drop_stale_font_whitelist(profile_dir: Path) -> None:
    """Remove a font whitelist that Firefox saved into an old profile.

    That whitelist (Windows fonts only) blocks system fonts such as Noto Sans Myanmar,
    so Burmese shows as boxes even when the font is passed to Camoufox.
    """
    prefs = profile_dir / "prefs.js"
    if not prefs.exists():
        return
    lines = prefs.read_text(encoding="utf-8", errors="replace").splitlines()
    kept = [line for line in lines if STALE_FONT_PREF not in line]
    if len(kept) != len(lines):
        prefs.write_text("\n".join(kept) + "\n", encoding="utf-8")
        log.info("Removed stale %s pref from the browser profile.", STALE_FONT_PREF)


class StudioError(RuntimeError):
    """A prompt could not be completed in AI Studio."""


def _first_visible(page: Page, selectors: list[str], timeout_s: float) -> Optional[Locator]:
    deadline = time.monotonic() + timeout_s
    while True:
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    return loc
            except PlaywrightError:
                continue
        if time.monotonic() >= deadline:
            return None
        time.sleep(POLL_S)


def _any_visible(page: Page, selectors: list[str]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return True
        except PlaywrightError:
            continue
    return False


class StudioSession:
    def __init__(self, settings: Settings) -> None:
        self._s = settings
        self._cm: Optional[Camoufox] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None
        # Set from another thread to stop waiting for sign-in (the app's Stop button).
        self.cancelled = threading.Event()

    # ---- lifecycle -------------------------------------------------------

    def open(self) -> None:
        """Start Camoufox with the persistent profile and wait until AI Studio is usable."""
        self._s.profile_dir.mkdir(parents=True, exist_ok=True)
        _drop_stale_font_whitelist(self._s.profile_dir)
        if self._s.hide_dock_icon:
            hide_dock_icon()
        self._cm = Camoufox(
            headless=False,
            persistent_context=True,
            user_data_dir=str(self._s.profile_dir),
            # System Myanmar fonts; Camoufox's bundled fonts cannot show Burmese.
            fonts=list(self._s.fonts) or None,
            os=self._s.browser_os,
        )
        self._context = self._cm.__enter__()
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._open_new_chat(wait_for_login=True)
        log.info("AI Studio is ready in the browser window.")

    def close(self) -> None:
        if self._cm is not None:
            try:
                self._cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001 - best effort during shutdown
                log.exception("Error while closing the browser")
        self._cm = None
        self._context = None
        self._page = None

    def is_alive(self) -> bool:
        try:
            return self._page is not None and not self._page.is_closed()
        except PlaywrightError:
            return False

    # ---- prompt flow -----------------------------------------------------

    def run_prompt(self, prompt: str) -> str:
        """Start a fresh chat, paste the prompt, send it, and return the finished answer."""
        page = self._open_new_chat()
        self._ensure_empty_chat(page)

        box = _first_visible(page, PROMPT_BOX, 15)
        if box is None:
            self._snapshot("prompt-box-missing")
            raise StudioError("Could not find the AI Studio prompt box.")

        turns_before = page.locator(ANY_TURN).count()
        log.info("Pasting into %s (existing turns: %d).", page.url, turns_before)
        box.fill(prompt)
        if box.input_value() != prompt:
            self._snapshot("paste-mismatch")
            raise StudioError("Pasted text did not match the prompt box contents.")

        run = _first_visible(page, RUN_BUTTON, 5)
        if run is not None and run.is_enabled():
            run.click()
        else:
            box.press("ControlOrMeta+Enter")
        log.info("Prompt sent (%d characters).", len(prompt))

        return self._wait_for_answer(turns_before)

    def _wait_for_answer(self, turns_before: int) -> str:
        page = self._page
        assert page is not None
        started = time.monotonic()
        deadline = started + self._s.response_timeout_s
        last_text: Optional[str] = None
        stable_since = started
        idle_since: Optional[float] = None  # when the Stop button was last seen gone

        while time.monotonic() < deadline:
            time.sleep(POLL_S)
            now = time.monotonic()
            generating = _any_visible(page, STOP_BUTTON)
            idle_since = None if generating else (idle_since or now)

            turn = self._latest_model_turn(turns_before)
            if turn is None:
                if idle_since is not None and now - started > NO_MODEL_TURN_S:
                    self._snapshot("no-response-turn")
                    raise StudioError(
                        f"AI Studio did not start a response within {int(NO_MODEL_TURN_S)} seconds."
                    )
                continue

            error = self._model_error(turn)
            if error:
                self._snapshot("model-error")
                raise StudioError(f"AI Studio error: {error}")

            text = self._answer_text(turn)
            if text is None:
                continue
            if text != last_text:
                last_text = text
                stable_since = now
                continue
            if generating or now - stable_since < self._s.stable_seconds:
                continue
            if text:
                self._save_last_screenshot()
                return text
            # Finished with no answer text (e.g. only thoughts): return empty instead of waiting.
            if self._turn_done(turn) or now - stable_since >= EMPTY_ANSWER_GRACE_S:
                self._save_last_screenshot()
                log.warning("AI Studio finished without answer text; returning an empty answer.")
                return ""

        self._snapshot("response-timeout")
        raise StudioError("Timed out waiting for the AI Studio response.")

    def _latest_model_turn(self, turns_before: int) -> Optional[Locator]:
        """The newest model turn of this run, or None if it has not appeared yet."""
        page = self._page
        assert page is not None
        try:
            if page.locator(ANY_TURN).count() <= turns_before:
                return None
            turns = page.locator(MODEL_TURN)
            return turns.last if turns.count() else None
        except PlaywrightError:
            return None

    @staticmethod
    def _model_error(turn: Locator) -> str:
        """Error message AI Studio shows instead of an answer, or "" if none."""
        try:
            err = turn.locator(MODEL_ERROR)
            if err.count() == 0:
                return ""
            text = " ".join(err.first.inner_text().split())
            # Drop the material icon name ("error") that precedes the message.
            return re.sub(r"^error\s+", "", text) or "unknown error"
        except PlaywrightError:
            return ""

    @staticmethod
    def _turn_done(turn: Locator) -> bool:
        try:
            return turn.locator(TURN_DONE).count() > 0
        except PlaywrightError:
            return False

    @staticmethod
    def _answer_text(turn: Locator) -> Optional[str]:
        """Answer text of a model turn without its thoughts ("" if none yet), or None on a DOM error."""
        try:
            return turn.evaluate(
                """(el, [chunkSel, thoughtSel]) => Array.from(el.querySelectorAll(chunkSel))
                    .filter(c => !c.closest(thoughtSel))
                    .map(c => c.innerText.trim())
                    .filter(Boolean)
                    .join('\\n\\n')""",
                [ANSWER_CHUNKS, THOUGHT_CHUNK],
            )
        except PlaywrightError:
            return None

    # ---- navigation / login ----------------------------------------------

    def _open_new_chat(self, wait_for_login: bool = False) -> Page:
        """Load a fresh AI Studio chat. Each API request starts from a clean conversation."""
        page = self._page
        assert page is not None
        page.goto(self._s.studio_url, wait_until="domcontentloaded", timeout=60_000)

        if self._wait_for_prompt_box(page, 15):
            self._apply_system_instruction(page)
            return page
        if not wait_for_login:
            self._snapshot("not-ready")
            raise StudioError("AI Studio is not ready. Sign in again in the browser window.")

        log.warning(
            "Sign in to Google in the open browser window. Waiting up to %d seconds...",
            int(self._s.login_timeout_s),
        )
        if not self._wait_for_prompt_box(page, self._s.login_timeout_s):
            self._snapshot("login-timeout")
            raise StudioError("Timed out waiting for Google sign-in / AI Studio to load.")
        self._apply_system_instruction(page)
        return page

    def _wait_for_prompt_box(self, page: Page, timeout_s: float) -> bool:
        """Wait for the prompt box in 1 s slices so Stop and a closed window end the wait."""
        deadline = time.monotonic() + timeout_s
        while _first_visible(page, PROMPT_BOX, 1.0) is None:
            if self.cancelled.is_set():
                raise StudioError("Stopped while waiting for AI Studio.")
            if page.is_closed():
                raise StudioError("The browser window was closed before AI Studio loaded.")
            if time.monotonic() >= deadline:
                return False
        return True

    def _ensure_empty_chat(self, page: Page) -> None:
        """Never paste into a conversation that already has turns."""
        if page.locator(ANY_TURN).count() == 0:
            return
        log.warning("Chat opened with %d existing turns at %s; starting a new chat.",
                    page.locator(ANY_TURN).count(), page.url)
        new_chat = page.get_by_role("button", name="New chat")
        if new_chat.count():
            new_chat.first.click()
            page.wait_for_timeout(1500)
        if page.locator(ANY_TURN).count() == 0:
            return
        page.goto(self._s.studio_url, wait_until="domcontentloaded", timeout=60_000)
        _first_visible(page, PROMPT_BOX, 15)
        if page.locator(ANY_TURN).count() != 0:
            self._snapshot("chat-not-empty")
            raise StudioError("AI Studio still shows an existing conversation; refusing to paste into it.")

    def _apply_system_instruction(self, page: Page) -> None:
        """Select the saved System instruction named in config (no-op if unset).

        `system_instruction` is the title of an instruction already saved in AI Studio's
        System instructions dropdown. It is selected, not typed.
        """
        name = self._s.system_instruction
        if not name:
            return
        opened_panel = False
        if page.get_by_text(SYSTEM_DROPDOWN_TEXT).count() == 0 and name not in self._selected_name(page):
            page.get_by_text(SYSTEM_CARD_TEXT, exact=True).first.click()
            opened_panel = True
            page.wait_for_timeout(800)

        if name in self._selected_name(page):
            if opened_panel:
                page.keyboard.press("Escape")
            return

        trigger = page.get_by_text(SYSTEM_DROPDOWN_TEXT).first
        if trigger.count() == 0:
            trigger = page.locator("mat-select").filter(has_text=name).first
        trigger.click()
        page.wait_for_timeout(600)
        options = page.locator("mat-option")
        names = [t.strip() for t in options.all_inner_texts()]
        match = page.locator("mat-option").filter(has_text=re.compile(rf"^\s*{re.escape(name)}\s*$")).first
        if match.count() == 0:
            page.keyboard.press("Escape")
            if opened_panel:
                page.keyboard.press("Escape")
            self._snapshot("system-instruction-not-found")
            raise StudioError(
                f"System instruction {name!r} is not saved in AI Studio. Saved: {', '.join(names) or 'none'}."
            )
        match.click()
        page.wait_for_timeout(600)
        if name not in self._selected_name(page):
            self._snapshot("system-instruction-select-failed")
            raise StudioError(f"Could not select the System instruction {name!r} in AI Studio.")
        log.info("System instruction %r selected.", name)
        if opened_panel:
            page.keyboard.press("Escape")

    def _selected_name(self, page: Page) -> str:
        """Text shown in the System instructions dropdown (the selected saved instruction)."""
        try:
            return " ".join(page.locator("mat-select").all_inner_texts())
        except PlaywrightError:
            return ""

    # ---- diagnostics -----------------------------------------------------

    def _save_last_screenshot(self) -> None:
        """Keep the screen as it looked after the latest answer (debug/last-answer.png)."""
        page = self._page
        if page is None:
            return
        try:
            self._s.debug_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(self._s.debug_dir / "last-answer.png"), full_page=True)
        except Exception:  # noqa: BLE001 - diagnostics only
            log.exception("Could not save last-answer screenshot")

    def _snapshot(self, label: str) -> None:
        """Save a screenshot and HTML so selectors can be fixed. Contains page content: stays local."""
        page = self._page
        if page is None:
            return
        try:
            self._s.debug_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            base = self._s.debug_dir / f"{stamp}-{label}"
            page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
            base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
            log.error("Saved debug snapshot: %s", base)
        except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
            log.exception("Could not save debug snapshot")
