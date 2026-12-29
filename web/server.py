"""FastAPI server - authenticated WebSocket game sessions with watch mode."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

import build_info
from engine.game_state import QuitToPortal
from web import db, game_manager
from web.auth import _cookies_secure, limiter
from web.auth import router as auth_router
from web.chat import router as chat_router
from web.key_map import BROWSER_TO_KEYSYM, WebKeyEvent, mod_flags

_log = logging.getLogger(__name__)

_IDLE_TTL_SECONDS = 12 * 60 * 60  # 12 hours
_IDLE_CHECK_INTERVAL = 5 * 60  # 5 minutes
_SESSION_CLEANUP_INTERVAL = 24 * 60 * 60  # 1 day
_CHAT_CLEANUP_INTERVAL = 24 * 60 * 60  # 1 day
_CHAT_RETENTION_SECONDS = 30 * 24 * 60 * 60  # 30 days


async def _evict_idle_sessions(ttl_seconds: float = _IDLE_TTL_SECONDS) -> None:
    """Forget sessions left disconnected too long. The save made on disconnect stands, even one made mid-mission."""
    for username in game_manager.get_idle_usernames(ttl_seconds):
        async with game_manager.lock(username):
            session = game_manager.get(username)
            if session is None or session.connected:  # ended, or back, since the list was made
                continue
            game_manager.unregister(username)


async def _idle_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(_IDLE_CHECK_INTERVAL)
        await _evict_idle_sessions()


async def _session_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(_SESSION_CLEANUP_INTERVAL)
        await db.delete_expired_sessions()


async def _chat_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(_CHAT_CLEANUP_INTERVAL)
        await db.delete_old_chat_messages(_CHAT_RETENTION_SECONDS)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    await db.init_db()
    idle_task = asyncio.create_task(_idle_cleanup_loop())
    session_task = asyncio.create_task(_session_cleanup_loop())
    chat_task = asyncio.create_task(_chat_cleanup_loop())
    yield
    for t in (idle_task, session_task, chat_task):
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass


app = FastAPI(lifespan=_lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.include_router(auth_router)
app.include_router(chat_router)


@app.middleware("http")
async def _security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if _cookies_secure():
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.get("/tileset.png")
async def serve_tileset() -> FileResponse:
    return FileResponse("data/terminal10x16_gs_ro.png", media_type="image/png")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/version")
async def version(response: Response) -> dict[str, str | None]:
    """Which commit this server was built from."""
    response.headers["Cache-Control"] = "no-store"
    return {"commit": build_info.commit(), "label": build_info.label()}


# ── Player WebSocket ──────────────────────────────────────────────────────────


async def _send_to_portal(ws: WebSocket) -> None:
    await ws.send_json({"type": "portal_redirect"})
    await ws.close()


async def _open_session(ws: WebSocket, username: str, user_id: int) -> game_manager.GameSession | None:
    """Accept *ws* and attach it to the player's game, or turn it away and return None.

    Call with the player's lock held. The session only counts as connected
    once the socket is accepted, so a client that drops first leaves it free.
    """
    session = game_manager.get(username)
    if session is not None:
        if session.connected:
            # Genuine duplicate - already playing.
            await ws.close(code=1008)
            return None
        # Reconnect: reuse the in-memory engine.
        await ws.accept()
    else:
        # New connection: load save from DB.
        saved = await db.load_game(user_id)
        await ws.accept()
        if saved is None:
            await _send_to_portal(ws)
            return None

        from engine.game_state import Engine
        from web.save_load import OutdatedSaveError, dict_to_engine, milestone

        engine = Engine()
        try:
            dict_to_engine(saved, engine)
        except OutdatedSaveError:
            # Dropped, or the player could neither resume it nor start another.
            await db.delete_game(user_id)
            await _send_to_portal(ws)
            return None
        session = game_manager.register(username, engine)
        session.milestone = milestone(engine)

    session.connected = True
    session.idle_since = None
    session.force_end = False
    return session


async def _save_milestone(session: game_manager.GameSession, user_id: int) -> None:
    """Save the run if it has reached another milestone, so that a server that dies takes little with it."""
    from web.save_load import engine_to_dict, milestone

    reached = milestone(session.engine)
    if reached == session.milestone:
        return
    session.milestone = reached
    async with game_manager.lock(session.username):
        # The run may have been ended while this waited its turn; don't bring it back.
        if session.force_end or game_manager.get(session.username) is not session:
            return
        try:
            await db.save_game(user_id, json.dumps(engine_to_dict(session.engine)))
        except Exception:
            # The game goes on, and is saved at the next milestone or on disconnect.
            _log.exception("could not save the run of %s", session.username)


@app.websocket("/ws")
async def game_session(ws: WebSocket) -> None:
    token = ws.cookies.get("session_token", "")
    user = await db.get_session_user(token)
    if user is None:
        await ws.close(code=1008)
        return

    username: str = user["username"]
    user_id: int = user["id"]

    def _quit_to_portal() -> None:
        raise QuitToPortal()

    input_queue: asyncio.Queue = asyncio.Queue()

    async def send_frame(data: dict) -> None:
        await session.broadcast(data)
        try:
            await ws.send_json(data)
        except (RuntimeError, WebSocketDisconnect):
            pass  # WS already closed; engine stops when it reads None from input_queue
        await _save_milestone(session, user_id)

    async def receive_loop() -> None:
        # Starlette ≥1.0 swallows WebSocketDisconnect inside iter_json(), so
        # the async-for exits normally on disconnect.  Use finally so the
        # sentinel always reaches run_async regardless of how the loop ends.
        try:
            async for msg in ws.iter_json():
                code_str = msg.get("code", "")
                key_str = code_str if code_str.startswith("Numpad") else msg.get("key", "")
                sym = BROWSER_TO_KEYSYM.get(key_str)
                if sym is None:
                    continue
                event = WebKeyEvent(
                    sym=sym,
                    mod=mod_flags(
                        shift=msg.get("shift", False),
                        ctrl=msg.get("ctrl", False),
                        alt=msg.get("alt", False),
                        meta=msg.get("meta", False),
                    ),
                    type=msg.get("type", "keydown"),
                    repeat=bool(msg.get("repeat", False)),
                )
                await input_queue.put(event)
        finally:
            await input_queue.put(None)

    async def _run() -> None:
        await asyncio.gather(engine.run_async(send_frame, input_queue), receive_loop())

    async with game_manager.lock(username):
        session = await _open_session(ws, username, user_id)
        if session is None:
            return
        engine = session.engine
        engine.on_quit = _quit_to_portal
        assert session._gather_task is None or session._gather_task.done()
        # Started under the lock, so that End Game always finds a task to cancel.
        session._gather_task = asyncio.create_task(_run())
    try:
        await session._gather_task
    except asyncio.CancelledError:
        pass
    except QuitToPortal:
        await db.delete_game(user_id)
        for q in list(session.watcher_queues):
            await q.put(game_manager.PORTAL_REDIRECT)
        try:
            await ws.send_json({"type": "portal_redirect"})
        except Exception:
            pass
        session.force_end = True  # skip auto-save in finally
    finally:
        if session.force_end:
            # Two cases: auth.py force-ended the session (save already handled),
            # or QuitToPortal (save deleted above). Either way: skip auto-save.
            game_manager.unregister(username)
        else:
            from datetime import UTC, datetime

            from web.save_load import engine_to_dict

            session.connected = False
            session.idle_since = datetime.now(UTC)
            for q in session.watcher_queues:
                await q.put(None)
            async with game_manager.lock(username):
                # The run may have been ended while this waited its turn; don't bring it back.
                if game_manager.get(username) is session:
                    await db.save_game(user_id, json.dumps(engine_to_dict(engine)))


# ── Watch WebSocket ───────────────────────────────────────────────────────────


@app.websocket("/ws/watch/{username}")
async def watch_session(ws: WebSocket, username: str) -> None:
    token = ws.cookies.get("session_token", "")
    user = await db.get_session_user(token)
    if user is None or user["username"] == username.lower():
        await ws.close(code=1008)
        return

    session = game_manager.get(username)
    if session is None or not session.connected:
        await ws.close(code=1008)
        return

    await ws.accept()

    q: asyncio.Queue = asyncio.Queue()
    session.watcher_queues.append(q)

    # Send current full snapshot immediately
    frame = session.make_full_frame(session.engine.CONSOLE_WIDTH, session.engine.CONSOLE_HEIGHT)
    if frame["tiles"]:
        await ws.send_json(frame)

    try:
        while True:
            # Race: frame from game vs client closing the WebSocket.
            # Without this, the loop blocks on q.get() and never notices a disconnect.
            get_task = asyncio.create_task(q.get())
            recv_task = asyncio.create_task(ws.receive())
            done, pending = await asyncio.wait(
                {get_task, recv_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
            if recv_task in done:
                break  # client disconnected or sent unexpected data
            data = get_task.result()
            if data is None:  # player disconnected / session ended
                try:
                    await ws.send_json({"type": "portal_redirect"})
                except Exception:
                    pass
                break
            if data is game_manager.PORTAL_REDIRECT:
                try:
                    await ws.send_json({"type": "portal_redirect"})
                except Exception:
                    pass
                break
            await ws.send_json(data)
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        if q in session.watcher_queues:
            session.watcher_queues.remove(q)


app.mount("/", StaticFiles(directory="web/static", html=True), name="static")
