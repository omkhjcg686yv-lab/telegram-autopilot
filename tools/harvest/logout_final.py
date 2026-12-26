#!/usr/bin/env python3
"""Log the user session out server-side, then remove the local credentials.
Keeps state.json, harvest.log, channel_state.json, channel.log and the exports."""
import asyncio, json, os, sys
from pathlib import Path
sys.path.insert(0, '/workspace/minshawi-harvest')
import harvest as H

WORK = Path('/workspace/minshawi-harvest')
KEEP = {'state.json', 'harvest.log', 'channel_state.json', 'channel.log'}

async def main():
    client = H.build_client()
    await client.connect()
    me = None
    try:
        me = await client.get_me()
        print('logged in as', getattr(me, 'first_name', None), getattr(me, 'id', None), flush=True)
        ok = await client.log_out()
        print('log_out() returned', ok, flush=True)
    finally:
        try:
            await client.disconnect()
        except Exception as exc:
            print('disconnect note:', type(exc).__name__, flush=True)
    removed = []
    for name in ('minshawi_harvest.session', 'minshawi_harvest.session-journal',
                 '.pending_login.json', '.tg_app.json'):
        p = WORK / name
        if p.exists():
            p.unlink()
            removed.append(name)
    print('removed:', removed, flush=True)
    left = sorted(p.name for p in WORK.iterdir() if p.name.startswith('.') or p.suffix in ('.session', '.json'))
    print('remaining dot/session/json files:', left, flush=True)

asyncio.run(main())
