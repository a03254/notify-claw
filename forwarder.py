#!/usr/bin/env python
"""clawbot notification forwarder.

Captures Windows toast notifications (via the WinRT UserNotificationListener)
and forwards each new one to WeChat through the OpenClaw `openclaw-weixin`
channel, by shelling out to:

    node <openclaw entry> message send --channel <ch> --target <t> --message <m> --json

Usage (always run via start_forwarder.cmd so UTF-8 + the venv are set):
    start_forwarder.cmd            # run the forwarder (default)
    start_forwarder.cmd selftest   # send one test message using config, then exit
    start_forwarder.cmd dry        # run, but log notifications instead of sending
"""
from __future__ import annotations

import asyncio
import json
import logging
import logging.handlers
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "forwarder.log"

DEFAULT_CONFIG = {
    "channel": "openclaw-weixin",
    "target": "auto",
    "openclaw_entry": "",
    "node_bin": "node",
    "poll_interval_seconds": 2.0,
    "forward_backlog_on_start": False,
    "dedup_window_seconds": 300,
    "max_body_chars": 1500,
    "message_template": "\U0001f514 {app}\n{title}\n{body}",
    "app_denylist": ["微信", "WeChat", "Weixin", "WeCom", "企业微信", "OpenClaw", "clawbot"],
    "app_allowlist": [],
    "send_timeout_seconds": 45,
    "send_retries": 2,
    "log_level": "INFO",
}

log = logging.getLogger("clawbot")

_LOCK_SOCK = None

# Prevent a console window from flashing when we spawn node.exe under pythonw.exe.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def acquire_single_instance(port: int = 48999) -> bool:
    """Bind a loopback port as a cross-process lock; returns False if another
    forwarder instance already holds it (prevents duplicate sends)."""
    global _LOCK_SOCK
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        return False
    s.listen(1)
    _LOCK_SOCK = s  # keep a reference for the process lifetime
    return True


# ── config ─────────────────────────────────────────────────────────────────

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
        except Exception as exc:
            print(f"[clawbot] WARNING: bad config.json ({exc!r}); using defaults", file=sys.stderr)
    else:
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def resolve_openclaw_entry(cfg: dict) -> str:
    """Locate the openclaw CLI JS entry so we can run it with node.exe directly
    (avoids the .cmd shim, which Python's subprocess can't launch without a shell
    and which mangles non-ASCII argv)."""
    if cfg.get("openclaw_entry"):
        p = Path(cfg["openclaw_entry"])
        if p.exists():
            return str(p)
        log.warning("configured openclaw_entry does not exist: %s", p)

    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "npm" / "node_modules" / "openclaw"
        candidates += [base / "openclaw.mjs", base / "dist" / "index.js"]
    # nvm / other global prefixes
    for env in ("OPENCLAW_ENTRY",):
        if os.environ.get(env):
            candidates.insert(0, Path(os.environ[env]))

    for c in candidates:
        if c.exists():
            return str(c)

    raise FileNotFoundError(
        "Could not locate the openclaw CLI entry. Set \"openclaw_entry\" in config.json "
        "to the full path of openclaw.mjs (e.g. "
        "C:\\Users\\<you>\\AppData\\Roaming\\npm\\node_modules\\openclaw\\openclaw.mjs)."
    )


# ── logging ────────────────────────────────────────────────────────────────

def resolve_self_target() -> list:
    """Auto-detect the logged-in user's own '<id>@im.wechat' address from OpenClaw
    state (~/.openclaw/openclaw-weixin/accounts/*.json). Returns a list of ids."""
    state = os.environ.get("OPENCLAW_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".openclaw")
    acct_dir = Path(state) / "openclaw-weixin" / "accounts"
    ids = []
    if acct_dir.is_dir():
        for f in sorted(acct_dir.glob("*.json")):
            if f.name.endswith(".sync.json"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            uid = data.get("userId")
            if uid:
                ids.append(uid)
    return ids


def setup_logging(level_name: str) -> None:
    level = getattr(logging, str(level_name).upper(), logging.INFO)
    log.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")

    fh = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    log.addHandler(fh)

    # Only add a console handler when a stream exists (it is None under pythonw.exe).
    stream = sys.stdout if sys.stdout is not None else sys.stderr
    if stream is not None:
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        sh = logging.StreamHandler(stream)
        sh.setFormatter(fmt)
        log.addHandler(sh)


# ── notification text extraction ─────────────────────────────────────────────

def extract_notification(notification):
    """Return (app_name, title, body) for a WinRT UserNotification."""
    try:
        app = notification.app_info.display_info.display_name if notification.app_info else ""
    except Exception:
        app = ""

    texts = []
    try:
        for binding in notification.notification.visual.bindings:
            try:
                for el in binding.get_text_elements():
                    if el.text:
                        texts.append(el.text)
            except Exception:
                pass
    except Exception:
        pass

    title = texts[0].strip() if texts else ""
    body = "\n".join(t.strip() for t in texts[1:]).strip()
    return app.strip(), title, body


# ── formatting + filtering ───────────────────────────────────────────────────

def should_forward(cfg: dict, app: str) -> bool:
    name = (app or "").lower()
    allow = [a.lower() for a in cfg.get("app_allowlist", []) if a]
    if allow:
        return any(a in name for a in allow)
    deny = [d.lower() for d in cfg.get("app_denylist", []) if d]
    return not any(d in name for d in deny)


def format_message(cfg: dict, app: str, title: str, body: str) -> str:
    max_chars = int(cfg.get("max_body_chars", 1500))
    if max_chars and len(body) > max_chars:
        body = body[:max_chars].rstrip() + " …"
    template = cfg.get("message_template") or "{app}\n{title}\n{body}"
    text = template.format(app=app or "通知", title=title, body=body)
    # collapse 3+ newlines and trailing/leading whitespace
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or (title or body or app)


# ── sender (runs on its own thread) ──────────────────────────────────────────

class Sender(threading.Thread):
    def __init__(self, cfg: dict, entry: str, dry: bool = False):
        super().__init__(daemon=True, name="sender")
        self.cfg = cfg
        self.entry = entry
        self.dry = dry
        self.q: "queue.Queue[str|None]" = queue.Queue()
        self._stop = False

    def submit(self, text: str) -> None:
        self.q.put(text)

    def stop(self) -> None:
        self._stop = True
        self.q.put(None)

    def run(self) -> None:
        while not self._stop:
            text = self.q.get()
            if text is None:
                break
            try:
                self._send_with_retries(text)
            except Exception as exc:
                log.error("sender crashed on one message: %r", exc)

    def _send_with_retries(self, text: str) -> None:
        if self.dry:
            log.info("DRY-RUN would send:\n%s", text)
            return
        retries = int(self.cfg.get("send_retries", 2))
        for attempt in range(retries + 1):
            ok, detail = self._send_once(text)
            if ok:
                log.info("sent -> %s/%s (%d chars)", self.cfg["channel"], self.cfg["target"], len(text))
                return
            log.warning("send attempt %d/%d failed: %s", attempt + 1, retries + 1, detail)
            if attempt < retries:
                time.sleep(2 + 2 * attempt)
        log.error("giving up on message after %d attempts:\n%s", retries + 1, text)

    def _send_once(self, text: str):
        cmd = [
            self.cfg.get("node_bin", "node"), self.entry,
            "message", "send",
            "--channel", self.cfg["channel"],
            "--target", str(self.cfg["target"]),
            "--message", text,
            "--json",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=int(self.cfg.get("send_timeout_seconds", 45)),
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return False, "timeout"
        except Exception as exc:
            return False, f"spawn error: {exc!r}"

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")
            return False, f"exit {proc.returncode}: {err[:300]}"
        return True, (proc.stdout or "").strip()[:300]


# ── capture loop ─────────────────────────────────────────────────────────────

async def capture_loop(cfg: dict, sender: Sender) -> None:
    from winsdk.windows.ui.notifications.management import (
        UserNotificationListener,
        UserNotificationListenerAccessStatus,
    )
    from winsdk.windows.ui.notifications import NotificationKinds

    listener = UserNotificationListener.current
    status = await listener.request_access_async()
    if status != UserNotificationListenerAccessStatus.ALLOWED:
        log.error("notification access not granted (status=%r). Cannot read notifications.", status)
        log.error("Open Settings > Privacy & security > Notifications and allow access, then retry.")
        return
    log.info("notification access granted")

    interval = float(cfg.get("poll_interval_seconds", 2.0))
    dedup_window = float(cfg.get("dedup_window_seconds", 300))

    seen_ids: dict[int, float] = {}        # notification id -> last seen monotonic time
    content_seen: dict[str, float] = {}    # content hash -> last forwarded monotonic time

    # Seed the backlog so we don't spam old notifications on startup.
    first = await listener.get_notifications_async(NotificationKinds.TOAST)
    now = time.monotonic()
    for n in first:
        seen_ids[n.id] = now
        if cfg.get("forward_backlog_on_start"):
            _maybe_forward(cfg, sender, n, content_seen, now, dedup_window)
    log.info("seeded %d existing notification(s); watching for new ones (poll=%.1fs)", len(seen_ids), interval)

    while True:
        await asyncio.sleep(interval)
        try:
            notes = await listener.get_notifications_async(NotificationKinds.TOAST)
        except Exception as exc:
            log.warning("failed to read notifications: %r", exc)
            continue

        now = time.monotonic()
        present = set()
        for n in notes:
            present.add(n.id)
            if n.id in seen_ids:
                seen_ids[n.id] = now
                continue
            seen_ids[n.id] = now
            _maybe_forward(cfg, sender, n, content_seen, now, dedup_window)

        # prune bookkeeping to stay bounded
        cutoff = now - max(dedup_window, 3600)
        for d in (seen_ids, content_seen):
            for k in [k for k, t in d.items() if t < cutoff and k not in present]:
                d.pop(k, None)


def _maybe_forward(cfg, sender, n, content_seen, now, dedup_window) -> None:
    try:
        app, title, body = extract_notification(n)
    except Exception as exc:
        log.warning("extract failed for id=%s: %r", getattr(n, "id", "?"), exc)
        return

    if not (title or body):
        return
    if not should_forward(cfg, app):
        log.debug("filtered out app=%r", app)
        return

    key = f"{app}\x1f{title}\x1f{body}"
    last = content_seen.get(key)
    if last is not None and (now - last) < dedup_window:
        log.debug("dedup skip app=%r title=%r", app, title)
        return
    content_seen[key] = now

    text = format_message(cfg, app, title, body)
    log.info("forwarding: app=%r title=%r", app, title[:60])
    sender.submit(text)


# ── entrypoints ──────────────────────────────────────────────────────────────

def cmd_selftest(cfg: dict, entry: str) -> int:
    sender = Sender(cfg, entry, dry=False)
    msg = format_message(cfg, "clawbot", "测试消息 / test",
                         "如果你在微信看到这条消息，说明转发链路已打通 ✅")
    ok, detail = sender._send_once(msg)
    if ok:
        log.info("selftest OK -> %s/%s. detail=%s", cfg["channel"], cfg["target"], detail)
        return 0
    log.error("selftest FAILED: %s", detail)
    return 1


def main() -> int:
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else "run"
    cfg = load_config()
    setup_logging(cfg.get("log_level", "INFO"))
    try:
        entry = resolve_openclaw_entry(cfg)
    except FileNotFoundError as exc:
        log.error("%s", exc)
        return 2
    log.info("openclaw entry: %s", entry)

    target = str(cfg.get("target", "")).strip()
    if target.lower() in ("", "auto", "self"):
        ids = resolve_self_target()
        if len(ids) == 1:
            cfg["target"] = ids[0]
        elif not ids:
            log.error("no logged-in WeChat account found — run: "
                      "openclaw channels login --channel openclaw-weixin")
            return 2
        else:
            log.error("multiple WeChat accounts found; set an explicit \"target\" in config.json: %s", ids)
            return 2
    log.info("config: channel=%s target=%s", cfg["channel"], cfg["target"])

    if mode == "whoami":
        print(cfg["target"])
        return 0

    if mode == "selftest":
        return cmd_selftest(cfg, entry)

    if not acquire_single_instance():
        log.info("another forwarder instance is already running; exiting")
        return 0

    dry = mode == "dry"
    sender = Sender(cfg, entry, dry=dry)
    sender.start()
    try:
        asyncio.run(capture_loop(cfg, sender))
    except KeyboardInterrupt:
        log.info("interrupted; shutting down")
    finally:
        sender.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
