"""Start the front door: python -m frontdoor  (serves on $PORT).

At startup it takes up the current run's unfinished events again. With SIMHOURS_RELAY_KEY
set it also runs the relay loop (frontdoor/relay.py) next to the HTTP server.
"""
import asyncio
import contextlib
import logging
import os

import uvicorn


def parse_dotenv_value(raw: str) -> str:
    """A .env value: quoted ("..." or '...') is taken as written up to the closing
    quote; unquoted is cut at an inline comment (whitespace then #) and stripped."""
    v = raw.strip()
    if v[:1] in ("'", '"'):
        end = v.find(v[0], 1)
        return v[1:end] if end > 0 else v[1:]
    if v.startswith("#"):
        return ""  # KEY=   # only a comment
    for i, ch in enumerate(v):
        if ch == "#" and v[i - 1] in " \t":
            return v[:i].rstrip()
    return v


DOTENV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")


def _load_dotenv(path: str = DOTENV, override: bool = True) -> None:
    """Loads .env of the repository, from whatever folder we are started. What .env names wins over the shell:
    an old key exported in ~/.bashrc once hid the good one, and every call was refused with HTTP 402."""
    if not os.path.exists(path):
        logging.getLogger("frontdoor").warning("%s does not exist: only the shell's variables are used", path)
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if override or k not in os.environ:
                os.environ[k] = parse_dotenv_value(v)


def startup_line(chain) -> str:
    """Which OpenRouter key and profile the model chain will use, as it finds them itself. Never more of the key than 12 characters."""
    key = next((chain._key(n) for n, lane in chain.lanes.items() if lane["provider"] == "openrouter"), "")
    profile = os.environ.get("MODEL_PROFILE") or "not set"
    return f"OpenRouter key {key[:12] + '...' if key else 'not set'}, MODEL_PROFILE {profile}: paid models {'on' if profile == 'graded' else 'off'}"


def main() -> None:
    _load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from .app import create_app  # import after .env is loaded
    from .config import settings
    from .store import Store

    log = logging.getLogger("frontdoor")
    from agent.loop import OperatorLoop

    loop = OperatorLoop(settings.workdir, os.environ.get("OPERATOR_TRACES", "traces"))
    log.info(startup_line(loop.model))
    app = create_app(on_event=loop.on_event, on_session=loop.on_session, store=Store(settings.db_path))
    tools = app.state.tools

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        tools.restarting = True
        log.info("recovered %d unfinished events", tools.recover())
        tools.restarting = False
        relay_task = None
        if settings.relay_key:  # no public address: take Sim Hours' calls over the relay
            from .relay import Relay, RelayClient
            relay = Relay(RelayClient(settings.relay_url, settings.relay_key), app)
            relay_task = asyncio.create_task(relay.run())
            log.info("relay transport on (%s)", settings.relay_url)
        else:
            log.warning("SIMHOURS_RELAY_KEY is empty: the relay is OFF")
        try:
            yield
        finally:
            if relay_task:
                relay_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await relay_task
            await tools.close()

    app.router.lifespan_context = lifespan
    # Without a signing secret HTTP calls are not checked: keep them on this machine.
    uvicorn.run(app, host="0.0.0.0" if settings.secret else "127.0.0.1", port=settings.port)


if __name__ == "__main__":
    main()
