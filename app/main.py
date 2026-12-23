"""Entrypoint: serve the setup/status page, and run the userbot once a session exists."""
from __future__ import annotations

import asyncio
import logging

import uvicorn

from .bot import SessionInvalid, run_bot
from .config import ConfigError, Settings, load_settings
from .logging_setup import log_event, setup_logging
from .persona import load_persona
from .policy import Policy
from .setup_flow import SetupFlow
from .state import RuntimeState
from .store import Store
from .telegram_login import default_login_factory
from .web import create_app

log = logging.getLogger("autopilot")


async def _bot_supervisor(
    settings: Settings,
    store: Store,
    policy: Policy,
    persona,
    state: RuntimeState,
) -> None:
    try:
        await run_bot(settings, store, policy, persona, state)
    except SessionInvalid as exc:
        state.last_error = "session_invalid"
        log_event(log, "session_invalid", level=logging.ERROR, detail=str(exc))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - keep the web server alive whatever happens
        state.last_error = type(exc).__name__
        log_event(log, "bot_crashed", level=logging.ERROR, error=type(exc).__name__)
        log.exception("bot crashed")


async def amain() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        logging.basicConfig(level=logging.ERROR)
        log.error("config_error: %s", exc)
        raise SystemExit(2) from exc

    setup_logging(settings.log_level)
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    store = Store(settings.db_path)
    policy = Policy(
        cooldown_seconds=settings.cooldown_seconds,
        hourly_cap=settings.hourly_cap,
        takeover_minutes=settings.takeover_minutes,
    )
    stored = store.get_json("policy")
    if isinstance(stored, dict):
        policy.restore(stored)
    persona = load_persona(settings.persona_path)
    state = RuntimeState()

    bot_task: asyncio.Task | None = None

    def start_bot() -> None:
        nonlocal bot_task
        if bot_task is not None and not bot_task.done():
            return
        bot_task = asyncio.create_task(_bot_supervisor(settings, store, policy, persona, state))

    flow = SetupFlow(
        session_path=settings.session_path,
        token=settings.setup_token,
        login_factory=default_login_factory(settings.api_id, settings.api_hash),
        on_done=start_bot,
    )

    app = create_app(settings, flow, state)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="0.0.0.0",
            port=settings.port,
            log_level="info",
            access_log=False,
            timeout_keep_alive=30,
        )
    )

    log_event(log, "service_started", **settings.describe())
    if settings.allowlist_all:
        log.warning(
            "event=allowlist_everyone action=replies_to_any_real_user blocklist=%s",
            len(settings.blocklist),
        )
    if flow.configured():
        log.info("event=session_found starting_userbot")
        start_bot()
    else:
        log.info("event=setup_required open_the_setup_page_with_the_token")

    try:
        await server.serve()
    finally:
        if bot_task is not None:
            bot_task.cancel()
            try:
                await bot_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await flow.close()
        store.close()
        log.info("event=service_stopped")


def main() -> None:
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
