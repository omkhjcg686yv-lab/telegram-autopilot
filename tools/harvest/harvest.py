#!/usr/bin/env python3
"""
One-time harvest: copy every recitation from the source bot's menu into the
user's own bot, using a logged-in Telegram user session.

Subcommands
  login      create the session file (interactive code / 2FA password can be
             supplied through env vars or files, so it runs without a TTY)
  preflight  connect with the existing session, resolve both bots, print who
             they are, send nothing
  run        the harvest itself (collect per section, then forward to the
             destination bot, resumable through state.json)
  status     print what state.json says, no network

Design rules baked in (do not relax them casually):
  * one session, one connection, strictly sequential - never parallel
  * a delay between taps and between forwards (see Config)
  * FloodWait: sleep exactly what Telegram asks, then continue the same
    operation; if the same operation floods more than
    Config.max_consecutive_floods times in a row the run stops and keeps its
    state instead of pushing harder
  * only audio/video is forwarded; photos, plain text and service messages are
    logged with a reason and dropped
  * the session file is deleted only after a fully successful run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

WORKDIR = Path(os.environ.get("HARVEST_WORKDIR", "/workspace/minshawi-harvest"))
SESSION_PATH = WORKDIR / "minshawi_harvest.session"
STATE_PATH = WORKDIR / "state.json"
LOG_PATH = WORKDIR / "harvest.log"

STATE_VERSION = 1


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    source: str = os.environ.get("HARVEST_SOURCE", "@Al_Minshawi_bot")
    destination: str = os.environ.get("HARVEST_DEST", "@MajlsAlQurraBot")
    # pacing (seconds)
    tap_delay: float = 6.0          # between menu taps
    forward_delay: float = 8.0      # between forwards to the destination bot
    poll_interval: float = 3.0      # how often we look for new messages
    quiet_window: float = 25.0      # a burst is over after this much silence
    max_wait_per_section: float = 1200.0
    max_depth: int = 3              # nested reply-keyboard menus
    max_consecutive_floods: int = 3
    flood_backoff_step: float = 3.0  # permanent extra delay after a flood
    # limits for dry runs / cautious first passes
    max_items_per_section: int = 800
    confirm_timeout: float = 15.0   # wait this long for the destination bot's reply
    abort_after_forwards: int = 0   # dry runs only
    workdir: Path = WORKDIR
    dry_run: bool = False


# --------------------------------------------------------------------------- #
# logging + state
# --------------------------------------------------------------------------- #
class Log:
    def __init__(self, path: Optional[Path], echo: bool = True):
        self.path = path
        self.echo = echo
        self.lines: list[str] = []
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {msg}"
        self.lines.append(line)
        if self.echo:
            print(line, flush=True)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class State:
    """Resume file. Written after every collected item and every forward."""

    def __init__(self, path: Path, cfg: Config, log: Log):
        self.path = path
        self.cfg = cfg
        self.log = log
        if path.exists():
            with open(path, encoding="utf-8") as fh:
                self.data = json.load(fh)
            log(f"state: loaded {path} "
                f"({len(self.data.get('sections', {}))} sections known)")
        else:
            self.data = {
                "version": STATE_VERSION,
                "source": cfg.source,
                "destination": cfg.destination,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "sections": {},
                "items": {},
                "stats": {"skipped": 0, "forwarded": 0, "flood_waits": 0},
            }
            log(f"state: new file {path}")

    # -- sections ---------------------------------------------------------- #
    def section(self, key: str) -> dict:
        return self.data["sections"].setdefault(
            key, {"status": "pending", "collected": 0, "forwarded": 0,
                  "skipped": 0, "taps": 0}
        )

    def section_status(self, key: str) -> str:
        return self.data["sections"].get(key, {}).get("status", "pending")

    def set_section(self, key: str, **kw) -> None:
        sec = self.section(key)
        sec.update(kw)
        self.save()

    # -- items ------------------------------------------------------------- #
    def item_key(self, section: str, media_id: str) -> str:
        return f"{section}|{media_id}"

    def add_item(self, section: str, item: dict) -> bool:
        key = self.item_key(section, item["media_id"])
        if key in self.data["items"]:
            return False
        item = dict(item)
        item["section"] = section
        item["forwarded"] = False
        item["collected_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.data["items"][key] = item
        self.section(section)["collected"] += 1
        self.save()
        return True

    def pending_items(self, section: Optional[str] = None) -> list[tuple[str, dict]]:
        out = []
        for key, item in self.data["items"].items():
            if item.get("forwarded"):
                continue
            if section and item.get("section") != section:
                continue
            out.append((key, item))
        out.sort(key=lambda kv: (kv[1].get("section", ""), kv[1].get("msg_id", 0)))
        return out

    def mark_forwarded(self, key: str, dest_msg_id: Optional[int]) -> None:
        item = self.data["items"][key]
        item["forwarded"] = True
        item["dest_msg_id"] = dest_msg_id
        item["forwarded_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.data["sections"][item["section"]]["forwarded"] += 1
        self.data["stats"]["forwarded"] += 1
        self.save()

    def bump(self, name: str, by: int = 1) -> None:
        self.data["stats"][name] = self.data["stats"].get(name, 0) + by
        self.save()

    def save(self) -> None:
        _atomic_write(self.path, self.data)

    # -- report ------------------------------------------------------------ #
    def summary(self) -> dict:
        items = self.data["items"]
        return {
            "sections": {k: v.get("status") for k, v in self.data["sections"].items()},
            "collected": len(items),
            "forwarded": sum(1 for i in items.values() if i.get("forwarded")),
            "pending": sum(1 for i in items.values() if not i.get("forwarded")),
            "skipped": self.data["stats"].get("skipped", 0),
            "flood_waits": self.data["stats"].get("flood_waits", 0),
        }


# --------------------------------------------------------------------------- #
# duck-typed message helpers (work on Telethon messages and on fakes)
# --------------------------------------------------------------------------- #
@dataclass
class Button:
    text: str
    row: int
    col: int
    inline: bool


def menu_buttons(msg: Any) -> list[Button]:
    rm = getattr(msg, "reply_markup", None)
    if rm is None:
        return []
    inline = "Inline" in type(rm).__name__
    out: list[Button] = []
    for r_i, row in enumerate(getattr(rm, "rows", None) or []):
        btns = getattr(row, "buttons", None)
        if btns is None:
            btns = row
        for c_i, b in enumerate(btns):
            text = getattr(b, "text", None)
            if text:
                out.append(Button(text=str(text), row=r_i, col=c_i, inline=inline))
    return out


def _mime_of(media: Any) -> str:
    return str(getattr(media, "mime_type", "") or "")


def classify(msg: Any) -> tuple[str, str]:
    """Return (kind, reason). kind is 'audio', 'video' or 'skip'."""
    if getattr(msg, "action", None) is not None:
        return "skip", "service message (join/leave/pin/...)"
    audio = getattr(msg, "audio", None) or getattr(msg, "voice", None)
    if audio is not None:
        return "audio", ""
    for name in ("video", "video_note", "gif"):
        if getattr(msg, name, None) is not None:
            return "video", ""
    doc = getattr(msg, "document", None)
    if doc is not None:
        mime = _mime_of(doc).lower()
        if mime.startswith("audio/"):
            return "audio", ""
        if mime.startswith("video/"):
            return "video", ""
        return "skip", f"document with mime {mime or 'unknown'}"
    if getattr(msg, "photo", None) is not None:
        return "skip", "photo"
    text = (getattr(msg, "raw_text", None) or getattr(msg, "text", None) or "")
    if str(text).strip():
        return "skip", "plain text message (no media)"
    return "skip", "message without audio/video media"


def media_identity(msg: Any) -> Optional[str]:
    """Stable id of the underlying file, so a re-tapped section does not
    create duplicates (Telegram reuses the same document id for the same file
    in the same bot chat)."""
    for name in ("audio", "voice", "video", "video_note", "gif", "document", "photo"):
        media = getattr(msg, name, None)
        if media is None:
            continue
        mid = getattr(media, "id", None)
        if mid:
            return f"{name}:{mid}"
        size = getattr(media, "size", None)
        if size:
            return f"{name}:size{size}"
    return None


def item_record(msg: Any, kind: str) -> dict:
    media = None
    for name in ("audio", "voice", "video", "video_note", "gif", "document"):
        media = getattr(msg, name, None)
        if media is not None:
            break
    caption = (getattr(msg, "raw_text", None) or getattr(msg, "text", None) or "")
    # duration/title/performer live on the document attributes, not on Document
    attrs = getattr(media, "attributes", None) or []
    def attr(name):
        for a in attrs:
            value = getattr(a, name, None)
            if value:
                return value
        return getattr(media, name, None)
    return {
        "msg_id": getattr(msg, "id", None),
        "media_id": media_identity(msg),
        "kind": kind,
        "mime": _mime_of(media) or None,
        "size": getattr(media, "size", None),
        "duration": attr("duration"),
        "title": attr("title"),
        "performer": attr("performer"),
        "caption": (caption or "").strip()[:500],
    }


# --------------------------------------------------------------------------- #
# the harvest itself
# --------------------------------------------------------------------------- #
class HarvestAbort(RuntimeError):
    pass


class Harvest:
    def __init__(self, cfg: Config, client: Any, state: State, log: Log,
                 sleep: Optional[Callable[[float], Awaitable[None]]] = None,
                 clock: Optional[Callable[[], float]] = None):
        self.cfg = cfg
        self.client = client
        self.state = state
        self.log = log
        self.sleep = sleep or asyncio.sleep
        self.clock = clock or time.monotonic
        self.source: Any = None
        self.destination: Any = None
        self.cursor: int = 0
        self.dest_cursor: int = 0
        self.latest_menu_msg: Any = None
        self._last_tap = 0.0
        self._last_forward = 0.0
        self._flood_streak: dict[str, int] = {}
        self.cap_hit: set[str] = set()
        self.forwarded_this_run = 0

    # -- flood-safe call wrapper ------------------------------------------- #
    async def tg(self, factory: Callable[[], Awaitable[Any]], what: str) -> Any:
        from telethon.errors import FloodWaitError, SlowModeWaitError
        while True:
            try:
                result = await factory()
                self._flood_streak[what] = 0
                return result
            except (FloodWaitError, SlowModeWaitError) as exc:
                streak = self._flood_streak.get(what, 0) + 1
                self._flood_streak[what] = streak
                seconds = int(getattr(exc, "seconds", 0) or 0)
                self.state.bump("flood_waits")
                self.log(f"FLOOD on {what}: Telegram asks for {seconds}s "
                         f"(flood #{streak} in a row). Sleeping exactly {seconds}s, "
                         f"then continuing the same call.")
                if streak > self.cfg.max_consecutive_floods:
                    raise HarvestAbort(
                        f"{what} flooded {streak} times in a row; stopping instead of "
                        f"pushing harder. State is saved, re-run to resume.")
                if "forward" in what and self.cfg.flood_backoff_step:
                    self.cfg.forward_delay += self.cfg.flood_backoff_step
                    self.log(f"pacing: forward_delay raised to "
                             f"{self.cfg.forward_delay:.0f}s for the rest of the run")
                await self.sleep(seconds)

    async def _pace(self, which: str) -> None:
        delay = self.cfg.tap_delay if which == "tap" else self.cfg.forward_delay
        last = self._last_tap if which == "tap" else self._last_forward
        wait = delay - (self.clock() - last)
        if last and wait > 0:
            await self.sleep(wait)
        if which == "tap":
            self._last_tap = self.clock()
        else:
            self._last_forward = self.clock()

    # -- setup ------------------------------------------------------------- #
    async def resolve(self) -> None:
        self.source = await self.tg(
            lambda: self.client.get_entity(self.cfg.source),
            f"resolve {self.cfg.source}")
        self.destination = await self.tg(
            lambda: self.client.get_entity(self.cfg.destination),
            f"resolve {self.cfg.destination}")
        self.log(f"source: {self.cfg.source} -> id={getattr(self.source, 'id', '?')} "
                 f"title={getattr(self.source, 'title', None) or getattr(self.source, 'first_name', '')!r}")
        self.log(f"destination: {self.cfg.destination} -> "
                 f"id={getattr(self.destination, 'id', '?')} "
                 f"title={getattr(self.destination, 'title', None) or getattr(self.destination, 'first_name', '')!r}")
        newest = await self.tg(
            lambda: self.client.get_messages(self.destination, limit=1),
            "get_messages dest baseline")
        self.dest_cursor = int(getattr(newest[0], "id", 0)) if newest else 0

    # -- collection -------------------------------------------------------- #
    async def _recent_messages(self, limit: int = 100) -> list[Any]:
        msgs = await self.tg(
            lambda: self.client.get_messages(self.source, limit=limit,
                                             min_id=self.cursor, reverse=True),
            "get_messages")
        return list(msgs or [])

    async def collect_burst(self, section_key: str, max_items: int,
                            startup_grace: float = 60.0) -> int:
        """Drain what the bot is sending now. Stops after quiet_window
        seconds without a new message, or max_wait_per_section."""
        started = self.clock()
        last_new = started
        seen_any = False
        items = 0
        while True:
            await self.sleep(self.cfg.poll_interval)
            batch = await self._recent_messages()
            if batch:
                for msg in batch:
                    self.cursor = max(self.cursor, int(getattr(msg, "id", 0) or 0))
                    buttons = menu_buttons(msg)
                    if buttons:
                        self.latest_menu_msg = msg
                    kind, reason = classify(msg)
                    if kind == "skip":
                        if buttons:
                            self.log(f"menu: keyboard in message "
                                     f"{getattr(msg, 'id', '?')} ({len(buttons)} buttons)")
                        else:
                            self.state.bump("skipped")
                            self.state.section(section_key)["skipped"] += 1
                            self.state.save()
                            self.log(f"skip msg {getattr(msg, 'id', '?')} in "
                                     f"[{section_key}]: {reason}")
                        continue
                    rec = item_record(msg, kind)
                    if not rec["media_id"]:
                        self.state.bump("skipped")
                        self.log(f"skip msg {rec['msg_id']} in [{section_key}]: "
                                 f"no stable media id")
                        continue
                    if self.state.add_item(section_key, rec):
                        items += 1
                        self.log(f"collected {kind} msg {rec['msg_id']} "
                                 f"({(rec['size'] or 0) / 1e6:.1f} MB) in "
                                 f"[{section_key}] - "
                                 f"{len(self.state.data['items'])} total")
                    else:
                        self.log(f"duplicate msg {rec['msg_id']} in [{section_key}] "
                                 f"(same file already recorded), ignored")
                seen_any = True
                last_new = self.clock()
                if items >= max_items:
                    self.cap_hit.add(section_key)
                    self.log(f"WARNING [{section_key}] hit the per-section cap of "
                             f"{max_items} items; the bot may have more. Raise "
                             f"--max-items-per-section and re-run that section "
                             f"by hand if so.")
                    break
            now = self.clock()
            quiet = self.cfg.quiet_window if seen_any else startup_grace
            if now - last_new >= quiet:
                break
            if now - started >= self.cfg.max_wait_per_section:
                self.log(f"[{section_key}] hit max_wait_per_section "
                         f"({self.cfg.max_wait_per_section:.0f}s), moving on")
                break
        return items

    async def press(self, msg: Any, btn: Button) -> None:
        await self._pace("tap")
        if btn.inline:
            await self.tg(lambda: msg.click(btn.row, btn.col), f"click {btn.text}")
        else:
            await self.tg(lambda: self.client.send_message(self.source, btn.text),
                          f"tap {btn.text}")

    # -- menu walking ------------------------------------------------------ #
    @staticmethod
    def _texts(msg: Any) -> tuple[str, ...]:
        return tuple(b.text for b in menu_buttons(msg))

    async def walk_menu(self, msg: Any, path: list[str], depth: int,
                        visited: set, seen_sigs: set) -> None:
        for btn in menu_buttons(msg):
            key = " / ".join(path + [btn.text])
            status = self.state.section_status(key)
            if status in ("collected", "forwarding", "done", "done_capped"):
                self.log(f"resume: [{key}] is {status}, not tapping it again")
                continue
            before_menu = self.latest_menu_msg
            await self.press(msg, btn)
            self.state.section(key)["taps"] += 1
            self.state.set_section(key, status="collecting")
            self.log(f"tapped [{key}] (depth {depth})")
            count = await self.collect_burst(key, self.cfg.max_items_per_section)
            self.log(f"[{key}] burst finished: {count} new item(s)")

            child = self.latest_menu_msg
            child_sig = self._texts(child) if child is not None else ()
            # A section that sent nothing but answered with a keyboard we have
            # never seen is a submenu. A keyboard we have already seen (bots
            # re-show the root menu after every burst) is not.
            is_submenu = (count == 0 and child is not None and child is not before_menu
                          and bool(child_sig) and child_sig not in seen_sigs)
            if is_submenu and depth + 1 < self.cfg.max_depth and id(child) not in visited:
                visited.add(id(child))
                seen_sigs.add(child_sig)
                self.log(f"[{key}] opened a submenu with "
                         f"{len(menu_buttons(child))} button(s), walking it")
                await self.walk_menu(child, path + [btn.text], depth + 1,
                                     visited, seen_sigs)

            self.state.set_section(key, status="collected")
            sent = await self.forward_pending(key)
            if sent:
                await self.confirm_destination(key)
            capped = key in self.cap_hit
            self.state.set_section(key, status="done_capped" if capped else "done")

    async def walk(self) -> None:
        await self._pace("tap")
        await self.tg(lambda: self.client.send_message(self.source, "/start"),
                      "send /start")
        self.log("sent /start")
        await self.collect_burst("__menu__", max_items=1)
        self.state.set_section("__menu__", status="done")
        root = self.latest_menu_msg
        if root is None:
            raise HarvestAbort("no reply keyboard appeared after /start; nothing to walk")
        self.log(f"root menu: {len(menu_buttons(root))} button(s): "
                 f"{[b.text for b in menu_buttons(root)]}")
        await self.walk_menu(root, [], 0, {id(root)}, {self._texts(root)})

    # -- destination confirmation ------------------------------------------ #
    async def confirm_destination(self, section: str) -> None:
        """Best effort: read what the destination bot says after a batch.
        Never fatal - a silent bot is logged, not treated as a failure."""
        if not self.cfg.confirm_timeout:
            return
        await self.sleep(5.0)
        deadline = self.clock() + self.cfg.confirm_timeout
        seen: list[str] = []
        while self.clock() < deadline and not seen:
            batch = await self.tg(
                lambda: self.client.get_messages(self.destination, limit=50,
                                                 min_id=self.dest_cursor,
                                                 reverse=True),
                "get_messages dest")
            for msg in batch or []:
                self.dest_cursor = max(self.dest_cursor,
                                       int(getattr(msg, "id", 0) or 0))
                if getattr(msg, "out", False):
                    continue
                text = (getattr(msg, "raw_text", None)
                        or getattr(msg, "text", None) or "").strip()
                if text:
                    seen.append(text)
            if not seen:
                await self.sleep(3.0)
        if seen:
            self.log(f"destination bot after [{section}]: {seen[-1][:200]!r}")
            self.state.set_section(section, dest_reply=seen[-1][:300])
        else:
            self.log(f"destination bot: no reply after [{section}] within "
                     f"{self.cfg.confirm_timeout:.0f}s (not fatal, forwarding "
                     f"state is what counts)")

    # -- forwarding -------------------------------------------------------- #
    async def forward_pending(self, section: Optional[str] = None) -> int:
        pending = self.state.pending_items(section)
        if not pending:
            return 0
        self.log(f"forwarding {len(pending)} item(s)"
                 + (f" for [{section}]" if section else " (leftover sweep)"))
        from telethon.errors import RPCError
        sent = 0
        consecutive_errors = 0
        for key, item in pending:
            await self._pace("forward")
            try:
                result = await self.tg(
                    lambda item=item: self.client.forward_messages(
                        self.destination, [item["msg_id"]], from_peer=self.source),
                    f"forward msg {item['msg_id']}")
            except RPCError as exc:
                # one bad item must not kill the run, but a wall of errors must
                consecutive_errors += 1
                self.state.bump("forward_errors")
                self.log(f"forward msg {item['msg_id']} FAILED "
                         f"({type(exc).__name__}: {str(exc)[:200]}) - left pending "
                         f"for a retry, error #{consecutive_errors} in a row")
                if consecutive_errors >= 5:
                    raise HarvestAbort(
                        "5 forwards failed in a row; stopping. State is saved, "
                        "re-run to resume (check the log for the error)")
                continue
            consecutive_errors = 0
            dest_id = None
            try:
                dest_id = result[0].id if result else None
            except Exception:
                dest_id = None
            self.state.mark_forwarded(key, dest_id)
            self.forwarded_this_run += 1
            sent += 1
            self.log(f"forwarded msg {item['msg_id']} -> {self.cfg.destination} "
                     f"(dest id {dest_id}) [{item['section']}]")
            if self.cfg.abort_after_forwards and \
                    self.forwarded_this_run >= self.cfg.abort_after_forwards:
                raise HarvestAbort(
                    f"stopping after {self.forwarded_this_run} forwards "
                    f"(abort_after_forwards)")
        for sec in sorted({item["section"] for _, item in pending}):
            if not self.state.pending_items(sec) and sec != "__menu__":
                current = self.state.section_status(sec)
                if current != "done_capped":
                    self.state.set_section(sec, status="done")
        return sent

    # -- whole run --------------------------------------------------------- #
    async def run(self) -> dict:
        await self.resolve()
        last = await self.tg(
            lambda: self.client.get_messages(self.source, limit=1),
            "get_messages baseline")
        self.cursor = int(getattr(last[0], "id", 0)) if last else 0
        self.log(f"baseline cursor: source chat newest message id = {self.cursor}")
        await self.walk()
        await self.forward_pending(None)
        summary = self.state.summary()
        self.log(f"summary: {json.dumps(summary, ensure_ascii=False)}")
        return summary


# --------------------------------------------------------------------------- #
# session helpers
# --------------------------------------------------------------------------- #
def delete_session(log: Log) -> None:
    for suffix in ("", "-journal"):
        path = Path(str(SESSION_PATH) + suffix)
        if path.exists():
            path.unlink()
            log(f"deleted session file {path}")


def _env_or(value: Optional[str], env: str) -> Optional[str]:
    return value or os.environ.get(env) or None


def _read_secret(path: Optional[str], env: str) -> Optional[str]:
    if path:
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(env) or None


def build_client():
    from telethon import TelegramClient
    api_id = _env_or(None, "TG_API_ID")
    api_hash = _env_or(None, "TG_API_HASH")
    if not api_id or not api_hash:
        sys.exit("missing TG_API_ID / TG_API_HASH in the environment "
                 "(create them at my.telegram.org)")
    return TelegramClient(str(SESSION_PATH), int(api_id), api_hash)


# --------------------------------------------------------------------------- #
# subcommands
# --------------------------------------------------------------------------- #
async def cmd_login(args) -> int:
    from telethon.errors import SessionPasswordNeededError
    WORKDIR.mkdir(parents=True, exist_ok=True)
    log = Log(None)
    phone = _env_or(args.phone, "TG_PHONE")
    code = _read_secret(args.code_file, "TG_CODE")
    password = _read_secret(args.password_file, "TG_PASSWORD")
    if not phone:
        sys.exit("missing phone: pass --phone or set TG_PHONE (international format, +20...)")
    client = build_client()
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        log(f"already authorized as id={me.id} @{me.username}")
        await client.disconnect()
        return 0
    log(f"requesting login code for {phone}")
    await client.send_code_request(phone)
    if not code:
        log("code sent. Re-run with TG_CODE=<code> (or --code-file) to finish; "
            "the code expires in a few minutes")
        await client.disconnect()
        return 2
    try:
        await client.sign_in(phone=phone, code=code)
    except SessionPasswordNeededError:
        if not password:
            log("two-step password needed: re-run with TG_PASSWORD=<password>")
            await client.disconnect()
            return 2
        await client.sign_in(password=password)
    me = await client.get_me()
    log(f"session saved to {SESSION_PATH} as id={me.id} @{me.username} "
        f"({me.first_name or ''})")
    await client.disconnect()
    return 0


async def cmd_preflight(args) -> int:
    if not SESSION_PATH.exists():
        sys.exit(f"no session at {SESSION_PATH}; run the login step first")
    log = Log(None)
    client = build_client()
    await client.connect()
    try:
        if not await client.is_user_authorized():
            sys.exit("session file exists but is not authorized")
        me = await client.get_me()
        log(f"logged in as id={me.id} @{me.username} "
            f"({me.first_name or ''} {me.last_name or ''})".rstrip())
        cfg = Config()
        for handle in (cfg.source, cfg.destination):
            entity = await client.get_entity(handle)
            log(f"resolved {handle}: id={entity.id} "
                f"title={(getattr(entity, 'title', None) or getattr(entity, 'first_name', '') or '')!r} "
                f"type={type(entity).__name__}")
        log("preflight ok: both bots resolved, nothing was sent")
    finally:
        await client.disconnect()
    return 0


async def run_pipeline(client, cfg: Config, log: Log, state_path: Path,
                       sleep=None, clock=None) -> dict:
    """Everything between 'a connected client' and 'summary' - shared by the
    real run and the dry-run tests."""
    state = State(state_path, cfg, log)
    harvest = Harvest(cfg, client, state, log, sleep=sleep, clock=clock)
    return await harvest.run()


async def cmd_run(args) -> int:
    if not SESSION_PATH.exists():
        sys.exit(f"no session at {SESSION_PATH}; run the login step first")
    WORKDIR.mkdir(parents=True, exist_ok=True)
    log = Log(LOG_PATH)
    cfg = Config()
    if args.tap_delay is not None:
        cfg.tap_delay = args.tap_delay
    if args.forward_delay is not None:
        cfg.forward_delay = args.forward_delay
    if args.quiet_window is not None:
        cfg.quiet_window = args.quiet_window
    if getattr(args, "poll_interval", None) is not None:
        cfg.poll_interval = args.poll_interval
    if getattr(args, "confirm_timeout", None) is not None:
        cfg.confirm_timeout = args.confirm_timeout
    if args.max_items_per_section is not None:
        cfg.max_items_per_section = args.max_items_per_section
    cfg.abort_after_forwards = args.abort_after_forwards or 0
    log(f"run start: source={cfg.source} dest={cfg.destination} "
        f"tap_delay={cfg.tap_delay}s forward_delay={cfg.forward_delay}s "
        f"quiet_window={cfg.quiet_window}s session={SESSION_PATH}")
    client = build_client()
    await client.connect()
    ok = False
    try:
        if not await client.is_user_authorized():
            sys.exit("session file exists but is not authorized")
        await run_pipeline(client, cfg, log, STATE_PATH)
        ok = True
    except HarvestAbort as exc:
        log(f"ABORT: {exc}")
        log("state saved; re-run the same command to resume where it stopped")
        return 3
    except KeyboardInterrupt:
        log("interrupted by user; state saved, re-run to resume")
        return 3
    finally:
        await client.disconnect()
    if ok:
        delete_session(log)
        log("run finished successfully; session file removed")
    return 0


def cmd_status(args) -> int:
    if not STATE_PATH.exists():
        print(f"no state file at {STATE_PATH}")
        return 1
    with open(STATE_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    items = data.get("items", {})
    print(json.dumps({
        "source": data.get("source"),
        "destination": data.get("destination"),
        "sections": {k: v.get("status") for k, v in data.get("sections", {}).items()},
        "collected": len(items),
        "forwarded": sum(1 for i in items.values() if i.get("forwarded")),
        "pending": sum(1 for i in items.values() if not i.get("forwarded")),
        "stats": data.get("stats"),
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="create the session file")
    p_login.add_argument("--phone")
    p_login.add_argument("--code-file")
    p_login.add_argument("--password-file")
    p_login.set_defaults(func=cmd_login)

    p_pre = sub.add_parser("preflight", help="resolve both bots, send nothing")
    p_pre.set_defaults(func=cmd_preflight)

    p_run = sub.add_parser("run", help="harvest (resumable)")
    p_run.add_argument("--tap-delay", type=float)
    p_run.add_argument("--forward-delay", type=float)
    p_run.add_argument("--quiet-window", type=float)
    p_run.add_argument("--poll-interval", type=float)
    p_run.add_argument("--confirm-timeout", type=float,
                       help="seconds to wait for the destination bot's reply")
    p_run.add_argument("--max-items-per-section", type=int)
    p_run.add_argument("--abort-after-forwards", type=int,
                       help="dry runs only: stop after N forwards")
    p_run.set_defaults(func=cmd_run)

    p_status = sub.add_parser("status", help="print state.json summary")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    if asyncio.iscoroutinefunction(args.func):
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
