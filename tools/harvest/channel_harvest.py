#!/usr/bin/env python3
"""Copy the audio/video of a public channel into his bot, in batches.
Reads history directly (no menus), resumable, same flood handling as the bot
harvest. Usage:
    python3 channel_harvest.py @ALHussarry [--max-seconds 85]
"""
import argparse, asyncio, json, os, sys, time
from pathlib import Path
sys.path.insert(0, '/workspace/minshawi-harvest')
import harvest as H

STATE = '/workspace/minshawi-harvest/channel_state.json'
LOG = Path("/workspace/minshawi-harvest/channel.log")


class ChannelHarvest:
    def __init__(self, client, cfg, state, log, sleep=asyncio.sleep, clock=time.monotonic):
        self.client, self.cfg, self.state, self.log = client, cfg, state, log
        self.sleep, self.clock = sleep, clock
        self.started = clock()
        self.flushed_cursor = 0
        self._last_forward = 0.0
        self._last_batch = 0
        self.floods = 0
        self._streak = 0

    async def tg(self, factory, what):
        from telethon.errors import FloodWaitError, SlowModeWaitError
        while True:
            try:
                out = await factory()
                self._streak = 0
                return out
            except (FloodWaitError, SlowModeWaitError) as exc:
                self._streak += 1
                secs = int(getattr(exc, "seconds", 0) or 0)
                self.floods += 1
                self.log(f"FLOOD on {what}: waiting exactly {secs}s (streak {self._streak})")
                if self._streak > 3:
                    raise SystemExit("flooded 3 times in a row; stopping, state is saved")
                await self.sleep(secs)

    def budget_left(self):
        return self.cfg["max_seconds"] - (self.clock() - self.started)

    async def pace(self):
        need = max(self.cfg["min_batch_gap"], self._last_batch * self.cfg["per_item_gap"])
        if self._last_forward:
            wait = need - (self.clock() - self._last_forward)
            if wait > 0:
                await self.sleep(wait)
        self._last_forward = self.clock()

    async def run(self):
        src = await self.tg(lambda: self.client.get_entity(self.cfg["source"]), "resolve source")
        self.src = src
        dst = await self.tg(lambda: self.client.get_entity(self.cfg["destination"]), "resolve dest")
        self.log(f"source: {self.cfg['source']} -> {getattr(src,'title','?')} ({src.id})")
        # tag once: these are not Minshawi items, so keep them out of his sections
        if not self.state.get("tagged"):
            await self.tg(lambda: self.client.send_message(
                dst, f"/mahfil_section {self.cfg['section']}"), "set section")
            self.state["tagged"] = True
            self.save()
            self.log(f"tagged the destination section as {self.cfg['section']!r}")
            await self.sleep(3)

        done = {str(k) for k in self.state.get("forwarded", {})}
        pending, cursor = [], self.state.get("cursor", 0)
        self.flushed_cursor = cursor
        total_seen = self.state.get("seen", 0)
        async for msg in self.client.iter_messages(src, min_id=cursor, reverse=True):
            if self.budget_left() < 8:
                self.log("budget reached while reading; stopping")
                break
            cursor = msg.id
            total_seen += 1
            kind, _ = H.classify(msg)
            if kind == "skip":
                continue
            if str(msg.id) in done:
                continue
            pending.append(msg.id)
            if len(pending) >= self.cfg["batch_size"]:
                await self.flush(dst, pending, cursor)
                pending = []
        if pending and self.budget_left() > 5:
            await self.flush(dst, pending, cursor)
        # never advance past items that were read but not forwarded
        self.state["cursor"] = self.flushed_cursor
        self.state["seen"] = total_seen
        self.save()
        self.log(f"done this chunk: seen={total_seen} forwarded={len(self.state.get('forwarded', {}))} "
                 f"floods={self.floods} cursor={cursor}")
        return self.state

    async def flush(self, dst, ids, cursor):
        await self.pace()
        if self.budget_left() < 5:
            return
        res = await self.tg(lambda: self.client.forward_messages(dst, ids, from_peer=self.src),
                            f"forward {len(ids)} ids")
        got = len(res or [])
        for src_id in ids[:got]:
            self.state.setdefault("forwarded", {})[str(src_id)] = True
        self.state["cursor"] = cursor
        self.flushed_cursor = cursor
        self._last_batch = got
        self.save()
        self.log(f"batch: forwarded {got}/{len(ids)} (total {len(self.state['forwarded'])})")

    def save(self):
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh)
        os.replace(tmp, STATE)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--max-seconds", type=float, default=85)
    ap.add_argument("--section", default="unsorted")
    ap.add_argument("--batch-size", type=int, default=25)
    a = ap.parse_args()
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    log = H.Log(LOG)
    cfg = {"source": a.source, "destination": "@MajlsAlQurraBot",
           "section": a.section, "batch_size": a.batch_size,
           "per_item_gap": 1.0, "min_batch_gap": 3.0,
           "max_seconds": a.max_seconds}
    client = H.build_client()
    await client.connect()
    try:
        h = ChannelHarvest(client, cfg, state, log)
        st = await h.run()
        print(f"STATS forwarded={len(st.get('forwarded', {}))} cursor={st.get('cursor')} "
              f"seen={st.get('seen')} floods={h.floods}")
    finally:
        await client.disconnect()

asyncio.run(main())
