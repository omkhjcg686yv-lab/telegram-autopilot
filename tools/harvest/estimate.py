#!/usr/bin/env python3
"""How long a harvest takes at the configured pacing, measured on the fake
client (sleep time only, so it is a floor: real network round-trips add to it).

    python3 estimate.py            # 300 items, 7 sections, default pacing
    python3 estimate.py 300 6 8    # items, tap_delay, forward_delay
"""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import dryrun as D
import harvest as H


class BigClient(D.FakeClient):
    per_section = 43

    def _bot_reacts(self, text: str) -> None:
        if text == "/start":
            self._emit(self.source_id, "أهلا بك")
            self._emit(self.source_id, "اختر القسم:",
                       reply_markup=D.FakeReplyMarkup(D.ROOT_ROWS))
            return
        for row in D.ROOT_ROWS:
            if text in row:
                self._emit_section(text)
                return
        self._emit(self.source_id, "لم أفهم",
                   reply_markup=D.FakeReplyMarkup(D.ROOT_ROWS))

    def _emit_section(self, section: str) -> None:
        self._emit(self.source_id, "", action=SimpleNamespace(kind="pinned"))
        for i in range(self.per_section):
            key = f"{section}:{i}"
            self._emit(self.source_id, f"تلاوة {i + 1} - {section}",
                       audio=D.FakeMedia(D._media_id(key), "audio/mpeg",
                                         18_000_000, 300))
        self._emit(self.source_id, "تم ✅",
                   reply_markup=D.FakeReplyMarkup(D.ROOT_ROWS))


async def main(items: int, tap: float, fwd: float) -> None:
    tmp = Path(tempfile.mkdtemp())
    clock = D.FakeClock()
    client = BigClient(clock)
    buttons = sum(len(row) for row in D.ROOT_ROWS)
    client.per_section = max(1, round(items / buttons))
    cfg = D.make_cfg(tap_delay=tap, forward_delay=fwd)
    log = H.Log(None, echo=False)
    summary = await H.run_pipeline(client, cfg, log, tmp / "state.json",
                                   sleep=clock.sleep, clock=clock)
    elapsed = clock.t - 1000.0
    calls = len(client.tap_times) + client.forward_count
    print(f"items forwarded      : {summary['forwarded']}")
    print(f"taps                 : {len(client.tap_times)}")
    print(f"forwards             : {client.forward_count}")
    print(f"pacing               : tap {tap}s, forward {fwd}s, "
          f"poll {cfg.poll_interval}s, quiet {cfg.quiet_window}s")
    print(f"sleep time           : {elapsed:.0f}s = {elapsed / 60:.1f} min")
    print(f"plus network latency : ~{calls * 0.4 / 60:.1f} min at 0.4s per call "
          f"({calls} calls)")
    print(f"realistic total      : {(elapsed + calls * 0.4) / 60:.0f}-"
          f"{(elapsed + calls * 0.8) / 60:.0f} min "
          f"(the source bot's own sending speed adds to the collection part)")


if __name__ == "__main__":
    args = sys.argv[1:]
    n = int(args[0]) if len(args) > 0 else 300
    t = float(args[1]) if len(args) > 1 else 6.0
    f = float(args[2]) if len(args) > 2 else 8.0
    asyncio.run(main(n, t, f))
