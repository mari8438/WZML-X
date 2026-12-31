"""Async client bridge for the Rust Auragram MTProto upload daemon."""

from asyncio import Lock, create_subprocess_exec, sleep
from contextlib import suppress
from json import loads
from logging import getLogger
from os import environ, makedirs, path as ospath
from secrets import token_urlsafe
from shutil import which
from uuid import uuid4

from aiohttp import ClientSession, ClientTimeout
from pyrogram.errors import FloodWait
from pyrogram.raw.types import InputPeerChannel, InputPeerChat, InputPeerSelf, InputPeerUser

from ....core.config_manager import Config

try:
    from pyrogram.errors import FloodPremiumWait
except ImportError:
    FloodPremiumWait = FloodWait

LOGGER = getLogger(__name__)


def _resolve_binary():
    configured = str(getattr(Config, "AURAGRAM_BIN", "") or "auragram-uploader").strip()
    found = which(configured)
    if found:
        return found
    for candidate in (
        ospath.join(ospath.expanduser("~"), ".local", "bin", "auragram-uploader"),
        ospath.join("rust", "auragram-uploader", "target", "release", "auragram-uploader"),
    ):
        if ospath.isfile(candidate):
            return candidate
    return None


def _extract_peer_spec(raw_peer):
    if isinstance(raw_peer, InputPeerChannel):
        return {
            "kind": "channel",
            "id": int(raw_peer.channel_id),
            "access_hash": int(raw_peer.access_hash),
        }
    if isinstance(raw_peer, InputPeerChat):
        return {
            "kind": "chat",
            "id": int(raw_peer.chat_id),
            "access_hash": 0,
        }
    if isinstance(raw_peer, InputPeerUser):
        return {
            "kind": "user",
            "id": int(raw_peer.user_id),
            "access_hash": int(raw_peer.access_hash),
        }
    if isinstance(raw_peer, InputPeerSelf):
        return {"kind": "self", "id": 0, "access_hash": 0}
    raise ValueError(f"Unsupported peer type for Auragram upload: {type(raw_peer).__name__}")


class AuragramClient:
    _proc = None
    _lock = Lock()
    _secret = ""
    _listen = "127.0.0.1:6810"
    _session = None
    _peer_cache = {}

    @classmethod
    def enabled(cls):
        return bool(getattr(Config, "USE_AURAGRAM", False)) and _resolve_binary() is not None

    @classmethod
    def _base_url(cls):
        listen = str(getattr(Config, "AURAGRAM_LISTEN", "") or cls._listen).strip()
        return f"http://{listen}"

    @classmethod
    def _headers(cls):
        return {"Authorization": f"Bearer {cls._secret}"}

    @classmethod
    async def ensure_running(cls):
        if not bool(getattr(Config, "USE_AURAGRAM", False)):
            return False
        binary = _resolve_binary()
        if not binary:
            LOGGER.warning("USE_AURAGRAM is enabled, but 'auragram-uploader' binary was not found.")
            return False

        async with cls._lock:
            if cls._proc is not None and cls._proc.returncode is None:
                return True

            listen = str(getattr(Config, "AURAGRAM_LISTEN", "") or cls._listen).strip()
            cls._listen = listen
            cls._secret = (
                str(getattr(Config, "AURAGRAM_RPC_SECRET", "") or "").strip()
                or environ.get("AURAGRAM_RPC_SECRET", "").strip()
                or token_urlsafe(32)
            )
            session_dir = str(
                getattr(Config, "AURAGRAM_SESSION_DIR", "") or "configs/auragram"
            ).strip()
            makedirs(session_dir, mode=0o700, exist_ok=True)

            env = dict(environ)
            env["AURAGRAM_RPC_SECRET"] = cls._secret
            env["AURAGRAM_LISTEN"] = listen
            env["AURAGRAM_SESSION_DIR"] = session_dir

            cls._proc = await create_subprocess_exec(binary, env=env)
            timeout = ClientTimeout(total=2)
            async with ClientSession(timeout=timeout) as session:
                for _ in range(30):
                    if cls._proc.returncode is not None:
                        LOGGER.error(
                            "auragram-uploader exited early with code %s",
                            cls._proc.returncode,
                        )
                        cls._proc = None
                        return False
                    try:
                        async with session.get(f"{cls._base_url()}/health") as resp:
                            if resp.status == 200:
                                LOGGER.info(
                                    "Auragram Rust upload engine ready at %s (pid=%s)",
                                    cls._base_url(),
                                    cls._proc.pid,
                                )
                                return True
                    except Exception:
                        pass
                    await sleep(0.25)

            LOGGER.error("auragram-uploader did not become ready at %s", cls._base_url())
            await cls.shutdown()
            return False

    @classmethod
    async def _get_session(cls):
        if cls._session is None or cls._session.closed:
            cls._session = ClientSession(
                timeout=ClientTimeout(total=None, sock_connect=15, sock_read=300)
            )
        return cls._session

    @classmethod
    async def warmup(cls, auth_kind, credential, dc_id=2):
        if not credential or not await cls.ensure_running():
            return False
        try:
            session = await cls._get_session()
            async with session.post(
                f"{cls._base_url()}/warmup",
                headers=cls._headers(),
                json={
                    "auth_kind": auth_kind,
                    "credential": credential,
                    "api_id": int(Config.TELEGRAM_API),
                    "api_hash": str(Config.TELEGRAM_HASH),
                    "dc_id": int(dc_id),
                },
                timeout=ClientTimeout(total=25),
            ) as resp:
                ok = resp.status == 200
                if ok:
                    LOGGER.info("Auragram warmed up %s MTProto session.", auth_kind)
                else:
                    LOGGER.warning("Auragram warmup (%s) HTTP %s", auth_kind, resp.status)
                return ok
        except Exception as err:
            LOGGER.warning("Auragram warmup (%s) failed: %s", auth_kind, err)
            return False

    @classmethod
    async def shutdown(cls):
        if cls._session is not None and not cls._session.closed:
            with suppress(Exception):
                await cls._session.close()
        cls._session = None
        cls._peer_cache.clear()
        if cls._proc is not None:
            proc = cls._proc
            cls._proc = None
            if proc.returncode is None:
                with suppress(Exception):
                    proc.terminate()
                try:
                    await proc.wait()
                except Exception:
                    with suppress(Exception):
                        proc.kill()

    @classmethod
    async def cancel_job(cls, job_id):
        if not cls._secret or not job_id:
            return False
        timeout = ClientTimeout(total=5)
        with suppress(Exception):
            async with ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{cls._base_url()}/cancel",
                    headers=cls._headers(),
                    json={"job_id": job_id},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return bool(data.get("cancelled"))
        return False

    @classmethod
    async def upload_and_send(
        cls,
        *,
        pyro_client,
        auth_kind,
        credential,
        chat_id,
        file_path,
        file_name=None,
        media_type="document",
        thumb_path=None,
        caption_html="",
        reply_to_msg_id=None,
        top_msg_id=None,
        silent=True,
        duration=0,
        width=0,
        height=0,
        supports_streaming=True,
        performer=None,
        title=None,
        workers=16,
        pool_size=None,
        progress_cb=None,
        is_cancelled=None,
    ):
        if not await cls.ensure_running():
            raise RuntimeError("auragram-uploader daemon is unavailable")

        cache_key = (id(pyro_client), str(chat_id))
        cached_peer = cls._peer_cache.get(cache_key)
        from time import time as _now

        if cached_peer and cached_peer[1] > _now():
            peer_spec = cached_peer[0]
        else:
            raw_peer = await pyro_client.resolve_peer(chat_id)
            peer_spec = _extract_peer_spec(raw_peer)
            cls._peer_cache[cache_key] = (peer_spec, _now() + 300)
        job_id = uuid4().hex
        payload = {
            "job_id": job_id,
            "auth_kind": auth_kind,
            "credential": credential,
            "api_id": int(Config.TELEGRAM_API),
            "api_hash": str(Config.TELEGRAM_HASH),
            "peer": peer_spec,
            "reply_to_msg_id": int(reply_to_msg_id) if reply_to_msg_id else None,
            "top_msg_id": int(top_msg_id) if top_msg_id else None,
            "silent": bool(silent),
            "file_path": ospath.abspath(file_path),
            "file_name": file_name or ospath.basename(file_path),
            "media_type": media_type,
            "thumb_path": ospath.abspath(thumb_path)
            if thumb_path and str(thumb_path).lower() != "none"
            else None,
            "caption_html": str(caption_html or ""),
            "duration": float(duration or 0),
            "width": int(width or 0),
            "height": int(height or 0),
            "supports_streaming": bool(supports_streaming),
            "performer": performer,
            "title": title,
            "workers": max(1, min(64, int(workers or 16))),
            "pool_size": max(1, min(64, int(pool_size))) if pool_size else None,
        }

        done_event = None
        session = await cls._get_session()
        async with session.post(
            f"{cls._base_url()}/upload",
            headers=cls._headers(),
            json=payload,
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(f"auragram-uploader HTTP {resp.status}: {body[:400]}")

            async for raw_line in resp.content:
                if is_cancelled and is_cancelled():
                    await cls.cancel_job(job_id)
                    raise RuntimeError("cancelled")
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                event = loads(line)
                kind = event.get("event")
                if kind == "progress":
                    if progress_cb is not None:
                        await progress_cb(
                            int(event.get("uploaded") or 0),
                            int(event.get("total") or 0),
                        )
                elif kind == "done":
                    done_event = event
                elif kind == "error":
                    fw = event.get("flood_wait")
                    err_msg = str(event.get("error") or "Unknown Auragram upload error")
                    if fw:
                        raise FloodWait(value=int(fw))
                    raise RuntimeError(err_msg)

        if not done_event or not done_event.get("message_id"):
            raise RuntimeError("auragram-uploader stream ended without message_id")

        return await pyro_client.get_messages(
            chat_id=int(done_event["chat_id"]),
            message_ids=int(done_event["message_id"]),
        )
