#!/usr/bin/env python3
"""Post-fix re-check: reciter -> section -> surah -> play, then رجوع.
Verifies the played title against the merged seed's reciter field.
Read-only (buttons + one play + one download of a small file)."""
import argparse, asyncio, json, os, sys, time
sys.path.insert(0, '/workspace/minshawi-harvest')
import harvest as H

SEED = json.load(open('/workspace/minshawi-harvest/mahfil_seed_merged.json', encoding='utf-8'))
import re as _re, unicodedata as _ud
_DIAC = _re.compile('[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]')


def norm(t):
    t = _ud.normalize('NFKC', t or '')
    t = _DIAC.sub('', t)
    t = _re.sub(r'[\U0001F000-\U0001FAFF\u2190-\u21FF\u2600-\u27BF\uFE0F]', ' ', t)
    for a, b in (('أ', 'ا'), ('إ', 'ا'), ('آ', 'ا'), ('ٱ', 'ا'), ('ى', 'ي'),
                 ('ة', 'ه'), ('ؤ', 'و'), ('ئ', 'ي')):
        t = t.replace(a, b)
    t = _re.sub(r'[^\w\s\u0600-\u06FF-]', ' ', t)
    return ' '.join(t.split())


TITLE_RECITER = {}
for _i in SEED['items']:
    TITLE_RECITER.setdefault(norm(_i['title']), set()).add(_i['reciter'])
UID_RECITER = {_i['file_unique_id']: _i['reciter'] for _i in SEED['items']}


def seed_reciters_for(title):
    t = norm(title)
    if t in TITLE_RECITER:
        return TITLE_RECITER[t]
    hits = set()
    for k, rs in TITLE_RECITER.items():
        nk = norm(k)
        if nk == t or (len(nk) > 15 and (nk.startswith(t[:45]) or t.startswith(nk[:45]))):
            hits |= rs
    return hits


def rows(msg):
    out = {}
    for b in H.menu_buttons(msg):
        out.setdefault(b.row, []).append((b.col, b))
    return [(r, [b for _, b in sorted(out[r])]) for r in sorted(out)]


def dump(msgs, label):
    print(f"\n=== {label} ===", flush=True)
    for m in msgs:
        print(f'[msg {m.id}]', norm(m.raw_text).replace(' | ', ' | ')[:800] or '(no text)', flush=True)
        for r, btns in rows(m):
            print('   row:', ' || '.join(b.text for b in btns), flush=True)
        d = getattr(m, 'document', None) or getattr(m, 'audio', None) or getattr(m, 'video', None)
        if d is not None:
            uid = getattr(d, 'file_unique_id', None) or ''
            print(f'   [media] {getattr(d,"mime_type",None)} {(getattr(d,"size",0) or 0)/1e6:.1f}MB '
                  f'uid={uid} uid_reciter={UID_RECITER.get(uid,"?")}', flush=True)


def find_btn(msgs, *needles):
    for m in msgs:
        for b in H.menu_buttons(m):
            if any(n in b.text for n in needles):
                return m, b
    return None, None


async def tap(client, dest, msg, btn, wait=7.0):
    t0 = time.time()
    await msg.click(btn.row, btn.col)
    await asyncio.sleep(wait)
    fresh = sorted([m for m in await client.get_messages(dest, limit=10)
                    if not getattr(m, 'out', False) and m.date.timestamp() >= t0 - 2], key=lambda m: m.id)
    edited = await client.get_messages(dest, ids=msg.id)
    changed = edited and (norm(edited.raw_text) != norm(msg.raw_text)
                          or len(H.menu_buttons(edited)) != len(H.menu_buttons(msg)))
    return fresh, (edited if changed else None)


async def path(client, dest, reciter, section, surah, expect):
    print(f'\n############ PATH: {reciter} -> {section} -> {surah} (expect {expect}) ############', flush=True)
    await client.send_message(dest, '/start')
    await asyncio.sleep(6)
    msgs = sorted([m for m in await client.get_messages(dest, limit=4) if not getattr(m, 'out', False)],
                  key=lambda m: m.id)
    m, b = find_btn(msgs, 'محافل')
    fresh, ed = await tap(client, dest, m, b, 7)
    view = ed or (fresh[-1] if fresh else m)
    m, b = find_btn([view], reciter)
    if not b:
        print('FAIL: reciter button not found', flush=True); return
    fresh, ed = await tap(client, dest, m, b, 7)
    view = ed or (fresh[-1] if fresh else m)
    dump([view], f'reciter view {b.text}')
    m, b = find_btn([view], section)
    if not b:
        print('FAIL: section button not found', flush=True); return
    fresh, ed = await tap(client, dest, m, b, 7)
    view = ed or (fresh[-1] if fresh else m)
    dump([view], f'section view {b.text}')
    header = norm(view.raw_text)
    print(f'   HEADER reciter correct: {expect in header}', flush=True)
    m, b = find_btn([view], surah)
    if not b:
        print('FAIL: surah button not found', flush=True); return
    fresh, ed = await tap(client, dest, m, b, 7)
    view = ed or (fresh[-1] if fresh else m)
    dump([view], f'surah view {b.text}')
    print(f'   HEADER reciter correct: {expect in norm(view.raw_text)}', flush=True)
    m, b = find_btn([view], '▶')
    if not b:
        print('FAIL: play button not found', flush=True); return
    t0 = time.time()
    await m.click(b.row, b.col)
    await asyncio.sleep(11)
    fresh = sorted([x for x in await client.get_messages(dest, limit=10)
                    if not getattr(x, 'out', False) and x.date.timestamp() >= t0 - 2], key=lambda x: x.id)
    dump(fresh, 'PLAY result')
    played = [x for x in fresh if (getattr(x, 'document', None) or getattr(x, 'audio', None))]
    if not played:
        print('FAIL: no audio arrived', flush=True); return
    p = played[-1]
    d = getattr(p, 'document', None) or getattr(p, 'audio', None)
    uid = getattr(d, 'file_unique_id', None) or ''
    reciters = {UID_RECITER[uid]} if uid in UID_RECITER else seed_reciters_for(p.raw_text)
    ok = any(expect in r for r in reciters)
    print(f'\n   PLAYED: {norm(p.raw_text)}', flush=True)
    print(f'   seed reciters for it: {sorted(reciters) or "NO MATCH"}', flush=True)
    print(f'   VERDICT: {"PASS" if ok else "FAIL"} (expected {expect})', flush=True)
    if (getattr(d, 'size', 0) or 0) < 30_000_000:
        f = await p.download_media(file='/tmp/recheck.bin')
        print(f'   downloaded {os.path.getsize(f)/1e6:.1f}MB head={open(f,"rb").read(4)!r}', flush=True)
        os.remove(f)
    # رجوع path, twice
    cur = view
    for step in (1, 2):
        try:
            mr, br = find_btn([cur], 'رجوع')
            if not br:
                print(f'   رجوع #{step}: button not found', flush=True); break
            await mr.click(br.row, br.col)
            await asyncio.sleep(6)
            after = await client.get_messages(dest, ids=mr.id)
            cur = after
            print(f'   رجوع #{step}: ok, message now reads: {norm(after.raw_text)[:130]!r}', flush=True)
        except Exception as exc:
            print(f'   رجوع #{step}: FAILED with {type(exc).__name__}: {exc}', flush=True); break


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--reciter', default='الحصري')
    ap.add_argument('--section', default='غير مصنّف')
    ap.add_argument('--surah', default='سورة المزمل')
    ap.add_argument('--expect', default='الحصري')
    ap.add_argument('--only', default='')
    a = ap.parse_args()
    client = H.build_client(); await client.connect()
    dest = await client.get_entity('@MajlsAlQurraBot')
    try:
        await path(client, dest, a.reciter, a.section, a.surah, a.expect)
    finally:
        await client.disconnect()
asyncio.run(main())
