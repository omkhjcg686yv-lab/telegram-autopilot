# Minshawi harvest - one-time copy of @Al_Minshawi_bot into @MajlsAlQurraBot

> One-off tool kept for reuse, **not** part of the autopilot runtime. It needs the account that owns the destination bot, because the bot's importer is owner-only.

Status: **built and dry-run verified, waiting for credentials. Nothing has
been sent to Telegram yet.** No login was attempted and the destination bot
was not touched.

## What was verified here (25 Dec, 13:42-13:46 EET)

- Telethon **1.46.0** installs and imports (`pip install --user telethon`,
  Python 3.10.12).
- Telegram's data centres are reachable: TCP 443 to 149.154.167.51,
  149.154.175.53 and 91.108.56.130 answers in 0-2 ms.
- Both bots exist, checked on their public preview pages:
  - `t.me/Al_Minshawi_bot` = **بوت تراث الشيخ المنشاوي ❤🌷**, description
    "بوت لنشر تراث الشيخ محمد صديق المنشاوى" - this is the source.
  - `t.me/MajlsAlQurraBot` = **مجلس القراء**, "رفيقك في القرآن والذكر والعلم:
    تلاوات، مصحف، حديث، ومساعد ذكي" - this is the destination.
  - `t.me/AlMinshawi_bot` = **المنشاوي ورفاقه** is a *different* bot and is not
    used anywhere.
- **Username resolution cannot be done without a login.** Measured, not
  assumed: an unauthenticated client connects fine (TCP + DH handshake,
  `is_user_authorized()` False), and `help.GetConfigRequest` succeeds
  (19 dc_options returned, so the key and the connection are good), but
  `contacts.ResolveUsernameRequest` comes back
  `AuthKeyUnregisteredError: The key is not registered in the system`. The
  method is auth-gated on Telegram's side, so `preflight` resolves both bots as
  the first step *after* login, sends nothing, and prints both ids and titles.
  (Two short probes like this were run without any account; their temporary
  session files were deleted. No login was attempted.)

## Files (all under /workspace/minshawi-harvest/)

| path | what |
|---|---|
| `harvest.py` | the harvest: `login`, `preflight`, `run`, `status` |
| `dryrun.py` | fake-client test suite, 12 scenarios, no network |
| `estimate.py` | how long N items take at a given pacing |
| `channel_harvest.py` | copies a public channel's audio/video into the bot in paced batches, resumable (26 Dec: the Husary run) |
| `fix_missing.py` | forwards the media the ascending cursor skipped (the oldest ids), chunk by chunk, until the missing list is empty |
| `recheck.py` | presses the real inline callbacks (reciter, section, surah, play, رجوع) and proves from the merged seed which reciter a played item belongs to |
| `logout_final.py` | logs the session out server-side, then deletes the local session and pending-login files, keeping state and logs |
| `state.json` | created by a run: what was collected/forwarded (resume file) |
| `harvest.log` | created by a run: one line per tap, item, skip, forward, flood |
| `minshawi_harvest.session` | **the session file. One known path.** Deleted by the script at the end of a successful run. If a run stops early, it stays so the resume can use it; delete this one file when the harvest is over. |

## What a run needs

1. `TG_API_ID` and `TG_API_HASH` - his own app credentials from
   my.telegram.org (Telegram refuses to build a client without them).
2. `TG_PHONE` - the account that will do the harvest. **It has to be the
   account that owns @MajlsAlQurraBot**, because the importer is owner-only.
3. `TG_CODE` - the login code Telegram sends to that account.
4. `TG_PASSWORD` - only if two-step verification is on.

Secrets go in as environment variables, never into a file in this folder and
never into a chat message.

## Commands, in order

```bash
cd /workspace/minshawi-harvest
export TG_API_ID=...  TG_API_HASH=...  TG_PHONE=+20...

python3 harvest.py login          # sends the code to the phone
python3 harvest.py login          # again with TG_CODE=<code> (+ TG_PASSWORD if 2FA)
python3 harvest.py preflight      # resolves both bots, prints ids, sends nothing
python3 harvest.py run            # the harvest, resumable
python3 harvest.py status         # progress from state.json, no network
```

If a run stops (flood streak, 5 refused forwards, Ctrl-C, lost connection):
run `python3 harvest.py run` again. Sections already finished are not tapped
again, items already forwarded are not forwarded again, and items are
de-duplicated by the file's Telegram document id, so re-tapping a half-finished
section does not create copies.

## Dry run

`python3 dryrun.py` - 12 scenarios, all passing: menu walk over 7 root buttons
and a 2-button submenu, audio/video kept and photo/text/service skipped with a
reason, pacing gaps, a FloodWait(30) slept exactly then continued, a flood
streak stopping the run, resume after a stop with no duplicate forwards,
re-tap de-duplication, a refused forward that does not kill the run, the
per-section cap, the CLI deleting the session on success and keeping it on
abort, and the classifier checked against real Telethon types.

## Pacing and how long it takes

Defaults: 6 s between menu taps, 8 s between forwards, poll every 3 s, a burst
is considered finished after 25 s of silence (60 s grace before the first
message of a section), 15 s waiting for the destination bot's confirmation.

`python3 estimate.py 300 6 8` on the fake client:

```
items forwarded      : 301
taps                 : 8
forwards             : 301
sleep time           : 2627s = 43.8 min
plus network latency : ~2.1 min at 0.4s per call (309 calls)
realistic total      : 46-48 min
```

So a 300-item harvest is roughly **45-50 minutes of deliberate waiting**, and
50-70 minutes wall-clock once the source bot's own sending speed for 300 files
of 5-40 MB is included. At 4 s per forward it drops to about 25-28 minutes;
do not go below 5 s.

## Safety rules the script enforces

- One session, one connection, strictly sequential. Nothing is parallelised
  and nothing is retried in a loop.
- `FloodWait`: sleeps **exactly** the number of seconds Telegram asks for,
  logs it, then continues the same call. If the same call floods more than 3
  times in a row it stops the run and keeps the state instead of pushing.
  A flood during forwarding also permanently raises the forward delay by 3 s.
- Only audio and video are forwarded. Photos, plain text, status text and
  service messages are logged with a reason (`skip msg N in [section]: photo`,
  `... service message`, `... plain text message (no media)`) and dropped.
- A refused forward (`CHAT_FORWARDS_RESTRICTED` and friends) is logged, the
  item stays pending for a retry, and 5 failures in a row stop the run.
- A per-section cap (default 800) stops runaway collection and marks the
  section `done_capped` with a WARNING rather than silently truncating.

## What could get his account limited

1. **Bulk forwarding is the main exposure.** 300 forwards to one bot in one
   sitting is a lot of automated traffic. Mitigations: the 8 s pacing, one at
   a time, flood handling, stop-on-streak. Do not run two harvests at once, do
   not lower the forward delay, and do not repeat the harvest the same day.
2. **Long FloodWaits are normal** for this kind of volume - minutes, sometimes
   an hour or more. The script waits it out; that is the point of it. If
   Telegram floods it three times in a row the run stops and the account rests.
3. **A new-login alert** will arrive on his phone. The session that alert
   refers to has full access to the account until the file is deleted, which
   the script does at the end of a successful run.
4. **The destination bot's own limits**: it receives 300 media messages in
   bursts and answers with one summary per burst; the script logs that reply
   after every section (`destination bot after [section]: '...'`), so a silent
   or rejecting bot shows up in the log immediately rather than at the end.
5. **Content protection**: if the source bot's chat has forwarding disabled,
   every forward fails with `CHAT_FORWARDS_RESTRICTED` and the run stops after
   5. The fallback would be download-and-re-upload, which needs bandwidth and
   disk and is deliberately not implemented.

## recheck.py - the regression checker worth keeping

`recheck.py` is the one to run after any change to the محافل section. It walks
the section the way a person does - القراء, then a reciter, then a section, then
a surah, then play - and after each press it prints the message text, the button
rows it actually got, and for media the `file_unique_id` together with the
reciter the merged seed says that id belongs to. A wrong attribution therefore
shows up as `uid_reciter` disagreeing with the reciter screen it came from,
which is exactly the failure it was written to catch.

What it needs:

- `harvest.py` beside it: it does `sys.path.insert(0, '/workspace/minshawi-harvest')`
  and `import harvest as H` for the client, the log and `menu_buttons`.
- The merged seed at `/workspace/minshawi-harvest/mahfil_seed_merged.json`,
  in the per-item-reciter shape (`version` and `items`, each item carrying
  `reciter`). It indexes the seed by normalised title and by
  `file_unique_id` at import time.
- A live logged-in session for the account that owns the destination bot. It
  is read-only in intent: button presses, one play, one small download.

The same three assumptions hold for `channel_harvest.py`, `fix_missing.py` and
`logout_final.py`: they are the scripts that ran from `/workspace/minshawi-harvest`
on 26 Dec and are kept byte for byte as the record of that run, so they expect
that working directory and `harvest.py` beside them rather than being run from
inside this repo.

Two notes for reuse with a new reciter:

- `channel_harvest.py` tags the destination with `/mahfil_section <section>`
  before forwarding. Since 26 Dec the bot also takes `/mahfil_reciter <slug>`
  (`minshawi`, `husary`), which decides which reciter new imports are
  attributed to; set it before a run so the copies land under the right reciter
  rather than the default one.
- The bot now browses as reciters, then sections, then surahs, so a channel run
  for a third reciter needs a reciter entry in `bot/content/seed_mahafil.py`
  before its items can be browsed as their own.

## Known limits

- The menu is assumed to be a reply keyboard (pressing = sending the button
  text); inline keyboards are handled too, via a click.
- Submenus are followed only when a section sends no media and answers with a
  keyboard that has not been seen before (bots re-show the root menu after
  every burst, which is why that rule is narrow). Depth is capped at 3.
- The per-section cap is checked after each poll, so a very chatty bot can
  overshoot it by one batch.
- Section identity is the button path text. If the bot renames its buttons
  between runs, the state will treat them as new sections.
