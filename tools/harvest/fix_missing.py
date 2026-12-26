#!/usr/bin/env python3
"""Forward the channel media that the ascending cursor skipped (the oldest ids).
Computes the missing list once into missing_ids.json, then forwards it in
paced batches, chunk by chunk, until it is empty. Same flood handling."""
import argparse, asyncio, json, os, sys
from pathlib import Path
sys.path.insert(0, '/workspace/minshawi-harvest')
import harvest as H

STATE = '/workspace/minshawi-harvest/channel_state.json'
MISS = '/workspace/minshawi-harvest/missing_ids.json'
LOG = Path('/workspace/minshawi-harvest/channel.log')


def save_state(state):
    tmp = STATE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-seconds', type=float, default=100)
    ap.add_argument('--batch-size', type=int, default=25)
    ap.add_argument('--compute-only', action='store_true')
    a = ap.parse_args()
    log = H.Log(LOG)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    fwd = state.setdefault('forwarded', {})
    client = H.build_client()
    await client.connect()
    try:
        from telethon.errors import FloodWaitError, SlowModeWaitError
        src = await client.get_entity('@ALHussarry')
        dst = await client.get_entity('@MajlsAlQurraBot')
        if os.path.exists(MISS):
            missing = json.load(open(MISS))
        else:
            media = []
            async for m in client.iter_messages(src, limit=None):
                if H.classify(m)[0] != 'skip':
                    media.append(m.id)
            missing = [i for i in media if str(i) not in fwd]
            missing.sort()
            json.dump(missing, open(MISS, 'w'))
            log(f'missing list computed: {len(missing)}')
        missing = [i for i in missing if str(i) not in fwd]
        print(f'start: missing={len(missing)}', flush=True)
        if a.compute_only or not missing:
            return
        import time
        started = time.monotonic()
        sent_total = 0
        while missing:
            if a.max_seconds - (time.monotonic() - started) < 25:
                print('budget reached', flush=True)
                break
            batch, missing = missing[:a.batch_size], missing[a.batch_size:]
            try:
                res = await client.forward_messages(dst, batch, from_peer=src)
            except (FloodWaitError, SlowModeWaitError) as exc:
                secs = int(getattr(exc, 'seconds', 0) or 0)
                log(f'FLOOD: waiting exactly {secs}s')
                print(f'FLOOD wait {secs}s', flush=True)
                await asyncio.sleep(secs)
                missing = batch + missing
                break
            got = len(res or [])
            for sid in batch[:got]:
                fwd[str(sid)] = True
            sent_total += got
            save_state(state)
            json.dump(missing, open(MISS, 'w'))
            log(f'batch: forwarded {got}/{len(batch)} (total {len(fwd)})')
            print(f'batch {got}/{len(batch)} total={len(fwd)} left={len(missing)}', flush=True)
            await asyncio.sleep(max(3.0, got * 1.0))
        print(f'DONE sent_this_chunk={sent_total} total={len(fwd)} left={len(missing)}', flush=True)
    finally:
        await client.disconnect()

asyncio.run(main())
