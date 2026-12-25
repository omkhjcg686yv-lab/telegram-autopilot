#!/usr/bin/env python3
"""
Dry run of the harvest with a fake Telegram client and a fake source bot.
No network, no login, no Telegram account touched.

Run:  python3 dryrun.py            (one line per test)
      python3 dryrun.py -v         (also dump each scenario's harvest log)
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
import traceback
import zlib
from pathlib import Path
from types import SimpleNamespace

import harvest as H
from telethon.errors import FloodWaitError


class FakeClock:
    """Time only moves when the harvest sleeps, so an hour-long run is instant
    while every wait is still recorded."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))
        self.t += max(0.0, float(seconds))


def flood(seconds: int) -> FloodWaitError:
    try:
        return FloodWaitError(None, seconds)
    except Exception:
        err = FloodWaitError.__new__(FloodWaitError)
        err.seconds = seconds
        return err


class FakeEntity:
    def __init__(self, id: int, title: str) -> None:
        self.id = id
        self.title = title
        self.first_name = title
        self.username = None


class FakeMedia:
    def __init__(self, mid: int, mime: str, size: int, duration: int = 180,
                 title: str = "") -> None:
        self.id = mid
        self.mime_type = mime
        self.size = size
        self.duration = duration
        self.title = title
        self.performer = "محمد صديق المنشاوي"


class FakeButton:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeRow:
    def __init__(self, *texts: str) -> None:
        self.buttons = [FakeButton(t) for t in texts]


class FakeReplyMarkup:          # reply keyboard: type name has no "Inline"
    def __init__(self, rows) -> None:
        self.rows = [FakeRow(*r) for r in rows]


class FakeInlineMarkup:         # inline keyboard: type name contains "Inline"
    def __init__(self, rows) -> None:
        self.rows = [FakeRow(*r) for r in rows]


class FakeMsg:
    def __init__(self, mid: int, text: str = "", **kw) -> None:
        self.id = mid
        self.raw_text = text
        self.text = text
        self.action = None
        self.audio = None
        self.voice = None
        self.video = None
        self.video_note = None
        self.gif = None
        self.document = None
        self.photo = None
        self.reply_markup = None
        self.grouped_id = None
        self.on_click = None
        for key, value in kw.items():
            setattr(self, key, value)

    async def click(self, row: int, col: int):
        if self.on_click is None:
            raise RuntimeError("no click handler")
        return self.on_click(row, col)


ROOT_ROWS = [
    ("المصحف المرتل", "الإذاعة", "تلاوات خارجية"),
    ("تلاوات مرئية", "مصحف شعبة", "أذان وأناشيد"),
    ("معرض الصور",),
]
SUBMENU_ROWS = [("شعبة - رواية ١", "شعبة - رواية ٢")]


def _media_id(key: str) -> int:
    return zlib.crc32(key.encode("utf-8")) % 10_000_000 + 1000


class FakeClient:
    """Behaves like the bits of Telethon the harvest uses."""

    def __init__(self, clock: FakeClock, *, flood_at: int | None = None,
                 always_flood: bool = False, send_photos: bool = True) -> None:
        self.clock = clock
        self.source_id = 111
        self.dest_id = 222
        self.chats: dict[int, list[FakeMsg]] = {111: [], 222: []}
        self._next = {111: 5000, 222: 9000}
        self.entities = {
            "@Al_Minshawi_bot": FakeEntity(111, "بوت تراث الشيخ المنشاوي"),
            "@MajlsAlQurraBot": FakeEntity(222, "مجلس القراء"),
        }
        self.connected = False
        self.tap_times: list[tuple[float, str]] = []
        self.forward_times: list[tuple[float, int]] = []
        self.forward_count = 0
        self.flood_at = flood_at
        self.always_flood = always_flood
        self.flood_served = False
        self.send_photos = send_photos
        self.dest_messages: list[FakeMsg] = []
        self.msg_media: dict[int, int] = {}
        self.fail_forward_ids: set[int] = set()   # raise a plain RPCError for these
        self.always_fail_forward = False

    def _emit(self, chat_id: int, text: str = "", **kw) -> FakeMsg:
        self._next[chat_id] += 1
        msg = FakeMsg(self._next[chat_id], text, **kw)
        self.chats[chat_id].append(msg)
        return msg

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False

    async def is_user_authorized(self) -> bool:
        return True

    async def get_entity(self, handle: str) -> FakeEntity:
        return self.entities[handle]

    async def get_messages(self, peer, limit: int = 1, min_id: int = 0,
                           reverse: bool = False, **kw):
        chat_id = getattr(peer, "id", peer)
        msgs = [m for m in self.chats[chat_id] if m.id > (min_id or 0)]
        msgs.sort(key=lambda m: m.id)
        if not reverse:
            msgs = list(reversed(msgs))
        return msgs[:limit] if limit else msgs

    async def send_message(self, peer, text: str, **kw):
        chat_id = getattr(peer, "id", peer)
        self.tap_times.append((self.clock(), text))
        outgoing = self._emit(chat_id, text)
        self._bot_reacts(text)
        return outgoing

    async def forward_messages(self, peer, ids, from_peer=None, **kw):
        self.forward_count += 1
        self.forward_times.append((self.clock(), ids[0]))
        if self.always_fail_forward or \
                self.msg_media.get(ids[0]) in self.fail_forward_ids:
            from telethon.errors import RPCError
            err = RPCError.__new__(RPCError)
            Exception.__init__(err, "CHAT_FORWARDS_RESTRICTED")
            raise err
        if self.always_flood or (self.flood_at and self.forward_count == self.flood_at
                                and not self.flood_served):
            self.flood_served = True
            raise flood(30)
        chat_id = getattr(peer, "id", peer)
        msg = self._emit(chat_id, "",
                         audio=FakeMedia(ids[0], "audio/mpeg", 1_000_000),
                         out=True)
        self.dest_messages.append(msg)
        if len(self.dest_messages) % 3 == 0:
            self._emit(chat_id, f"تم استيراد {len(self.dest_messages)} تلاوة ✅",
                       out=False)
        return [msg]

    def _bot_reacts(self, text: str) -> None:
        if text == "/start":
            self._emit(self.source_id, "أهلا بك في بوت تراث الشيخ المنشاوي 🌷")
            self._emit(self.source_id, "اختر القسم:",
                       reply_markup=FakeReplyMarkup(ROOT_ROWS))
            return
        for rows in (ROOT_ROWS, SUBMENU_ROWS):
            for row in rows:
                if text in row:
                    if rows is ROOT_ROWS and text == "مصحف شعبة":
                        self._emit(self.source_id, "اختر الرواية:",
                                   reply_markup=FakeReplyMarkup(SUBMENU_ROWS))
                        return
                    self._emit_section(text)
                    return
        self._emit(self.source_id, "لم أفهم، اختر من القائمة:",
                   reply_markup=FakeReplyMarkup(ROOT_ROWS))

    def _emit_section(self, section: str) -> None:
        self._emit(self.source_id, "", action=SimpleNamespace(kind="pinned"))
        self._emit(self.source_id, f"جارٍ إرسال تلاوات قسم {section} …")
        if section == "معرض الصور":
            for i in range(2):
                self._emit(self.source_id, "",
                           photo=SimpleNamespace(id=_media_id(f"{section}:p{i}"),
                                                 size=200_000))
            return
        for i in range(3):
            key = f"{section}:{i}"
            if section == "تلاوات مرئية":
                msg = self._emit(self.source_id, f"تلاوة مرئية {i + 1}",
                                 video=FakeMedia(_media_id(key), "video/mp4",
                                                 20_000_000 + i * 1_000_000, 600))
            else:
                msg = self._emit(self.source_id, f"تلاوة {i + 1} - {section}",
                                 audio=FakeMedia(_media_id(key), "audio/mpeg",
                                                 5_000_000 + i * 12_000_000, 240))
            self.msg_media[msg.id] = _media_id(key)
        if self.send_photos:
            self._emit(self.source_id, "",
                       photo=SimpleNamespace(id=_media_id(f"{section}:photo"),
                                             size=150_000))
        self._emit(self.source_id, "تم ✅", reply_markup=FakeReplyMarkup(ROOT_ROWS))


# --------------------------------------------------------------------------- #
# scenarios
# --------------------------------------------------------------------------- #
def make_cfg(**kw) -> H.Config:
    cfg = H.Config()
    cfg.tap_delay = 6.0
    cfg.forward_delay = 8.0
    cfg.poll_interval = 3.0
    cfg.quiet_window = 25.0
    cfg.max_wait_per_section = 600.0
    cfg.confirm_timeout = 15.0
    for key, value in kw.items():
        setattr(cfg, key, value)
    return cfg


class Scenario:
    def __init__(self, tmpdir: Path, **client_kw) -> None:
        self.dir = tmpdir
        self.clock = FakeClock()
        self.client = FakeClient(self.clock, **client_kw)
        self.log = H.Log(tmpdir / "log.txt", echo=False)
        self.state_path = tmpdir / "state.json"
        self.cfg = make_cfg()

    async def run(self, client=None, **cfg_kw):
        for key, value in cfg_kw.items():
            setattr(self.cfg, key, value)
        return await H.run_pipeline(client or self.client, self.cfg, self.log,
                                    self.state_path, sleep=self.clock.sleep,
                                    clock=self.clock)

    def state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def logtext(self) -> str:
        return "\n".join(self.log.lines)


EXPECTED_ITEMS = 21          # 18 audio + 3 video; photos/text/service dropped
EXPECTED_SECTIONS = 10       # 7 root buttons, one of them a 2-button submenu


async def t1_menu_walk_and_filter(tmp: Path) -> str:
    sc = Scenario(tmp)
    summary = await sc.run()
    st = sc.state()
    items = st["items"]
    assert len(items) == EXPECTED_ITEMS, f"collected {len(items)} items, expected {EXPECTED_ITEMS}"
    assert summary["collected"] == EXPECTED_ITEMS
    assert summary["forwarded"] == EXPECTED_ITEMS, summary
    assert summary["pending"] == 0
    assert len(sc.client.dest_messages) == EXPECTED_ITEMS
    assert len(st["sections"]) == EXPECTED_SECTIONS, list(st["sections"])
    assert all(v["status"] == "done" for v in st["sections"].values()), st["sections"]
    kinds = {i["kind"] for i in items.values()}
    assert kinds == {"audio", "video"}, kinds
    assert all(i["mime"] in ("audio/mpeg", "video/mp4") for i in items.values())
    log = sc.logtext()
    assert "skip" in log and "photo" in log
    assert "service message" in log
    assert "plain text message" in log
    assert "جارٍ إرسال" not in log
    assert not any(i["kind"] == "skip" for i in items.values())
    assert "destination bot after" in log
    assert any(v.get("dest_reply") for v in st["sections"].values()), st["sections"]
    return (f"{len(items)} items from {EXPECTED_SECTIONS} sections, "
            f"{summary['skipped']} messages skipped, all forwarded")


async def t2_pacing(tmp: Path) -> str:
    sc = Scenario(tmp)
    await sc.run()
    taps = [t for t, _ in sc.client.tap_times]
    fwds = [t for t, _ in sc.client.forward_times]
    tap_gaps = [round(b - a, 3) for a, b in zip(taps, taps[1:])]
    fwd_gaps = [round(b - a, 3) for a, b in zip(fwds, fwds[1:])]
    assert tap_gaps and min(tap_gaps) >= sc.cfg.tap_delay - 1e-6, min(tap_gaps)
    assert fwd_gaps and min(fwd_gaps) >= sc.cfg.forward_delay - 1e-6, min(fwd_gaps)
    return (f"min gap between taps {min(tap_gaps)}s (>= {sc.cfg.tap_delay}s), "
            f"min gap between forwards {min(fwd_gaps)}s (>= {sc.cfg.forward_delay}s)")


async def t3_flood_wait_once(tmp: Path) -> str:
    sc = Scenario(tmp, flood_at=5)
    summary = await sc.run()
    assert summary["forwarded"] == EXPECTED_ITEMS, summary
    assert sc.state()["stats"]["flood_waits"] == 1
    assert 30 in sc.clock.sleeps, "did not sleep the exact FloodWait time"
    assert sc.cfg.forward_delay == 11.0, sc.cfg.forward_delay
    assert "FLOOD on forward" in sc.logtext()
    return ("FloodWait(30) slept exactly 30s, the same forward then went "
            "through, forward_delay raised 8s -> 11s, run finished")


async def t4_flood_never_retried_forever(tmp: Path) -> str:
    sc = Scenario(tmp, always_flood=True)
    try:
        await sc.run()
        raise AssertionError("expected HarvestAbort")
    except H.HarvestAbort as exc:
        msg = str(exc)
    st = sc.state()
    assert st["stats"]["flood_waits"] == sc.cfg.max_consecutive_floods + 1, st["stats"]
    pending = [i for i in st["items"].values() if not i["forwarded"]]
    assert pending, "state should keep unforwarded items for a resume"
    return (f"stopped after {st['stats']['flood_waits']} consecutive floods "
            f"({msg[:45]}...), state kept for resume")


async def t5_resume(tmp: Path) -> str:
    sc1 = Scenario(tmp)
    try:
        await sc1.run(abort_after_forwards=2)
        raise AssertionError("expected HarvestAbort")
    except H.HarvestAbort:
        pass
    st1 = sc1.state()
    first_section = "المصحف المرتل"
    assert st1["sections"][first_section]["status"] == "collected", st1["sections"][first_section]
    done_before = sum(1 for i in st1["items"].values() if i["forwarded"])
    assert done_before == 2, done_before

    sc2 = Scenario(tmp)
    summary = await sc2.run()
    st2 = sc2.state()
    forwarded_ids = [i["media_id"] for i in st2["items"].values() if i["forwarded"]]
    assert len(forwarded_ids) == len(set(forwarded_ids)) == EXPECTED_ITEMS
    assert summary["pending"] == 0
    assert all(v["status"] == "done" for v in st2["sections"].values()), st2["sections"]
    taps2 = [text for _, text in sc2.client.tap_times]
    assert first_section not in taps2, taps2
    assert len(st2["items"]) == EXPECTED_ITEMS, len(st2["items"])
    return (f"stopped after {done_before} forwards, resumed without re-tapping "
            f"[{first_section}], finished {summary['forwarded']}/{EXPECTED_ITEMS} "
            f"with no duplicates")


async def t6_retap_does_not_duplicate(tmp: Path) -> str:
    sc = Scenario(tmp)
    await sc.run()
    st = sc.state()
    victim = "الإذاعة"
    st["sections"][victim]["status"] = "pending"
    sc.state_path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")

    sc2 = Scenario(tmp)
    await sc2.run()
    st2 = sc2.state()
    assert victim in [t for _, t in sc2.client.tap_times], "section was not re-tapped"
    assert len(st2["items"]) == EXPECTED_ITEMS, len(st2["items"])
    ids = [i["media_id"] for i in st2["items"].values()]
    assert len(ids) == len(set(ids))
    assert "duplicate msg" in sc2.logtext()
    return (f"re-tapped [{victim}]: still {EXPECTED_ITEMS} items, duplicates "
            f"recognised by file id and dropped")


async def t7_no_menu_is_an_error(tmp: Path) -> str:
    class NoMenuClient(FakeClient):
        def _bot_reacts(self, text: str) -> None:
            self._emit(self.source_id, "أهلا بك")
    clock = FakeClock()
    client = NoMenuClient(clock)
    log = H.Log(tmp / "log.txt", echo=False)
    try:
        await H.run_pipeline(client, make_cfg(), log, tmp / "state.json",
                             sleep=clock.sleep, clock=clock)
        raise AssertionError("expected HarvestAbort")
    except H.HarvestAbort as exc:
        assert "no reply keyboard" in str(exc)
    return "no keyboard after /start -> clear abort, nothing forwarded"


async def t8_cli_end_to_end(tmp: Path) -> str:
    old = (H.SESSION_PATH, H.STATE_PATH, H.LOG_PATH, H.build_client)
    session = tmp / "minshawi_harvest.session"
    H.SESSION_PATH = session
    H.STATE_PATH = tmp / "state.json"
    H.LOG_PATH = tmp / "harvest.log"
    clock = FakeClock()
    client = FakeClient(clock)
    H.build_client = lambda: client
    args = SimpleNamespace(tap_delay=0.05, forward_delay=0.05, quiet_window=0.05,
                           poll_interval=0.01, max_items_per_section=None,
                           confirm_timeout=0, abort_after_forwards=0)
    try:
        session.write_text("fake sqlite session")
        rc = await H.cmd_run(args)
        assert rc == 0, rc
        assert not session.exists(), "session file survived a successful run"
        assert (tmp / "harvest.log").exists()
        assert len(json.loads((tmp / "state.json").read_text())["items"]) == EXPECTED_ITEMS

        H.STATE_PATH = tmp / "state2.json"
        clock2 = FakeClock()
        client2 = FakeClient(clock2)
        H.build_client = lambda: client2
        session.write_text("fake sqlite session")
        args.abort_after_forwards = 2
        rc = await H.cmd_run(args)
        assert rc == 3, rc
        assert session.exists(), "session file must be kept for the resume"
    finally:
        H.SESSION_PATH, H.STATE_PATH, H.LOG_PATH, H.build_client = old
    return "cmd_run: rc=0 + session deleted on success, rc=3 + session kept on abort"


async def t9_classifier_edges(tmp: Path) -> str:
    class Doc:
        def __init__(self, mime, mid=1):
            self.mime_type = mime
            self.id = mid
            self.size = 10

    audio_doc = FakeMsg(1, "x", document=Doc("audio/ogg"))
    video_doc = FakeMsg(2, "x", document=Doc("video/mp4"))
    pdf_doc = FakeMsg(3, "x", document=Doc("application/pdf"))
    photo = FakeMsg(4, "", photo=SimpleNamespace(id=9))
    service = FakeMsg(5, "", action=SimpleNamespace(kind="pinned"))
    plain = FakeMsg(6, "كلام")
    voice = FakeMsg(7, "", voice=FakeMedia(11, "audio/ogg", 100))
    gif = FakeMsg(8, "", gif=SimpleNamespace(id=12))
    cases = [(audio_doc, "audio"), (video_doc, "video"), (pdf_doc, "skip"),
             (photo, "skip"), (service, "skip"), (plain, "skip"),
             (voice, "audio"), (gif, "video")]
    for msg, want in cases:
        got, reason = H.classify(msg)
        assert got == want, (msg.id, got, want, reason)
    assert "application/pdf" in H.classify(pdf_doc)[1]
    assert H.media_identity(audio_doc) == "document:1"
    inline = FakeMsg(20, "", reply_markup=FakeInlineMarkup([("a", "b")]))
    reply = FakeMsg(21, "", reply_markup=FakeReplyMarkup([("a", "b")]))
    assert [b.inline for b in H.menu_buttons(inline)] == [True, True]
    assert [b.inline for b in H.menu_buttons(reply)] == [False, False]
    assert [b.text for b in H.menu_buttons(reply)] == ["a", "b"]
    return ("classifier + buttons ok (audio doc, video doc, pdf, photo, service, "
            "text, voice, gif, inline vs reply keyboard)")


async def t10_forward_error_is_survivable(tmp: Path) -> str:
    sc = Scenario(tmp)
    bad_id = _media_id("المصحف المرتل:0")
    sc.client.fail_forward_ids = {bad_id}
    summary = await sc.run()
    assert summary["forwarded"] == EXPECTED_ITEMS - 1, summary
    assert summary["pending"] == 1
    assert "FAILED" in sc.logtext() and "CHAT_FORWARDS_RESTRICTED" in sc.logtext()
    assert sc.state()["stats"]["forward_errors"] >= 1

    wall = tmp / "wall"
    wall.mkdir(exist_ok=True)
    sc2 = Scenario(wall)
    sc2.client.always_fail_forward = True
    try:
        await sc2.run()
        raise AssertionError("expected HarvestAbort")
    except H.HarvestAbort as exc:
        assert "5 forwards failed" in str(exc)
    return ("one refused forward logged twice (section pass + leftover sweep), "
            "left pending, run finished; 5 in a row stops the run")


async def t11_cap_is_visible(tmp: Path) -> str:
    sc = Scenario(tmp)
    await sc.run(max_items_per_section=2)
    st = sc.state()
    capped = [k for k, v in st["sections"].items() if v["status"] == "done_capped"]
    assert capped, st["sections"]
    assert "WARNING" in sc.logtext() and "per-section cap" in sc.logtext()
    # the cap is checked after each poll, so one batch can overshoot it
    assert len(st["items"]) <= 3 * len(capped), (len(st["items"]), len(capped))
    return (f"{len(capped)} section(s) marked done_capped with a loud warning "
            f"(soft cap: one poll batch can overshoot)")


async def t12_real_telethon_types(tmp: Path) -> str:
    """The fakes are duck-typed; make sure the same code works on real
    Telethon markup and document types (no connection involved)."""
    from datetime import datetime, timezone
    from telethon.tl import types

    reply = types.ReplyKeyboardMarkup(rows=[
        types.KeyboardButtonRow(buttons=[
            types.KeyboardButton(text="قسم ١", type=None),
            types.KeyboardButton(text="قسم ٢", type=None)])])
    inline = types.ReplyInlineMarkup(rows=[
        types.KeyboardInlineButtonRow(buttons=[
            types.KeyboardInlineButton(text="زر", type=None)])])
    holder = FakeMsg(1, "", reply_markup=reply)
    btns = H.menu_buttons(holder)
    assert [b.text for b in btns] == ["قسم ١", "قسم ٢"], btns
    assert not any(b.inline for b in btns)
    holder.reply_markup = inline
    btns = H.menu_buttons(holder)
    assert [b.text for b in btns] == ["زر"] and btns[0].inline, btns

    doc = types.Document(
        id=777, access_hash=1, file_reference=b"", date=datetime.now(timezone.utc),
        mime_type="audio/mpeg", size=12_000_000, dc_id=2,
        attributes=[types.DocumentAttributeAudio(duration=317, title="سورة",
                                                 performer="المنشاوي")])
    media = types.MessageMediaDocument(document=doc)
    real = types.Message(id=9, peer_id=types.PeerUser(user_id=1),
                         date=datetime.now(timezone.utc), message="تلاوة",
                         media=media)
    kind, reason = H.classify(real)
    assert kind == "audio", (kind, reason)
    rec = H.item_record(real, kind)
    assert rec["media_id"] == "audio:777", rec
    assert rec["mime"] == "audio/mpeg" and rec["size"] == 12_000_000, rec
    assert rec["duration"] == 317 and rec["performer"] == "المنشاوي", rec
    assert H.classify(FakeMsg(2, "", action=types.MessageActionPinMessage()))[0] == "skip"
    return "real ReplyKeyboardMarkup / ReplyInlineMarkup / Document / Message all classified correctly"


TESTS = [
    ("menu walk, audio/video only, skips logged", t1_menu_walk_and_filter),
    ("pacing between taps and forwards", t2_pacing),
    ("FloodWait sleeps exactly, then continues", t3_flood_wait_once),
    ("repeated floods stop the run", t4_flood_never_retried_forever),
    ("resume without redoing finished work", t5_resume),
    ("re-tap does not duplicate items", t6_retap_does_not_duplicate),
    ("no menu after /start aborts cleanly", t7_no_menu_is_an_error),
    ("cli run: session deleted on success, kept on abort", t8_cli_end_to_end),
    ("classifier and button edges", t9_classifier_edges),
    ("a refused forward does not kill the run", t10_forward_error_is_survivable),
    ("a per-section cap is visible, not silent", t11_cap_is_visible),
    ("real Telethon types, not just fakes", t12_real_telethon_types),
]


async def main(verbose: bool) -> int:
    failures = 0
    root = Path(tempfile.mkdtemp(prefix="harvest-dryrun-"))
    try:
        for name, fn in TESTS:
            tmp = Path(tempfile.mkdtemp(dir=root))
            try:
                detail = await fn(tmp)
                print(f"PASS  {name}\n      {detail}")
                if verbose:
                    logf = tmp / "log.txt"
                    if logf.exists():
                        print("      --- harvest log ---")
                        for line in logf.read_text(encoding="utf-8").splitlines()[:40]:
                            print("      " + line)
            except Exception as exc:
                failures += 1
                print(f"FAIL  {name}\n      {type(exc).__name__}: {exc}")
                if verbose:
                    traceback.print_exc()
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} dry-run scenarios passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("-v" in sys.argv or "--verbose" in sys.argv)))
