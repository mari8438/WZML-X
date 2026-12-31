from asyncio import TimeoutError, create_subprocess_exec, gather, sleep
from contextlib import suppress
from inspect import iscoroutinefunction
from pathlib import Path
from os import chmod, environ, getcwd, makedirs, path as ospath
from secrets import token_urlsafe
from shutil import which

from aioaria2 import Aria2WebsocketClient
from aiohttp import ClientError, ClientSession
from aioqbt.client import create_client
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .. import LOGGER, aria2_options
from .config_manager import BinConfig, Config


def wrap_with_retry(obj, max_retries=3):
    for attr_name in dir(obj):
        if attr_name.startswith("_"):
            continue

        attr = getattr(obj, attr_name)
        if iscoroutinefunction(attr):
            retry_policy = retry(
                stop=stop_after_attempt(max_retries),
                wait=wait_exponential(multiplier=1, min=1, max=5),
                retry=retry_if_exception_type(
                    (ClientError, TimeoutError, RuntimeError)
                ),
            )
            wrapped = retry_policy(attr)
            setattr(obj, attr_name, wrapped)
    return obj


def use_varno_engine():
    if not bool(getattr(Config, "USE_VARNO", False)):
        return False
    binary = str(getattr(Config, "VARNO_BIN", "") or "varno").strip()
    return bool(which(binary))


def get_varno_rpc_secret():
    secret = (
        str(getattr(Config, "VARNO_RPC_SECRET", "") or "").strip()
        or environ.get("VARNO_RPC_SECRET", "").strip()
    )
    if secret:
        return secret
    secret_path = Path("configs/ac/varno.secret")
    if secret_path.is_file():
        saved = secret_path.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    makedirs(secret_path.parent, exist_ok=True)
    generated = token_urlsafe(24)
    secret_path.write_text(generated, encoding="utf-8")
    chmod(secret_path, 0o600)
    return generated


async def _connect_aria2(retries=5, delay=2):
    from aioaria2.exceptions import Aria2rpcException

    token = get_varno_rpc_secret() if use_varno_engine() else None
    for i in range(retries):
        try:
            return await Aria2WebsocketClient.new(
                "http://127.0.0.1:6800/jsonrpc",
                token=token,
            )
        except Aria2rpcException:
            if i == retries - 1:
                raise
            await sleep(delay)


async def _wait_for_http(url, name, retries=30, delay=1):
    last_error = None
    for _ in range(retries):
        try:
            async with ClientSession() as session:
                async with session.get(url) as response:
                    if response.status < 500:
                        return
        except Exception as e:
            last_error = e
        await sleep(delay)
    raise RuntimeError(f"{name} did not become ready at {url}: {last_error}")


def use_rqbit_engine():
    if not bool(getattr(Config, "USE_RQBIT", False)):
        return False
    binary = str(getattr(Config, "RQBIT_BIN", "") or "rqbit").strip()
    return bool(which(binary))


def _rqbit_api_base():
    addr = str(getattr(Config, "RQBIT_API_ADDR", "") or "127.0.0.1:8090").strip()
    return f"http://{addr}"


async def _is_rqbit_ready(base_url):
    try:
        async with ClientSession() as session:
            async with session.get(f"{base_url}/", timeout=2) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("server") == "rqbit"
    except Exception:
        pass
    return False


def _resolve_qbit_binary():
    qbit_name = BinConfig.QBIT_NAME
    qbit_path = which(qbit_name)
    if not qbit_path and qbit_name != "qbittorrent-nox":
        LOGGER.warning(
            f"qBittorrent binary '{qbit_name}' was not found. "
            "Trying fallback 'qbittorrent-nox'."
        )
        qbit_name = "qbittorrent-nox"
        qbit_path = which(qbit_name)
    if not qbit_path:
        raise FileNotFoundError(
            f"qBittorrent binary '{BinConfig.QBIT_NAME}' was not found and "
            "fallback 'qbittorrent-nox' is unavailable."
        )
    return qbit_path


class TorrentManager:
    aria2 = None
    qbittorrent = None
    _rqbit_proc = None
    direct_gids = set()

    @classmethod
    async def initiate(cls):
        if cls.aria2:
            return
        try:
            cls.aria2 = await _connect_aria2()
            engine_name = "Varno (Rust)" if use_varno_engine() else "Aria2"
            LOGGER.info(f"{engine_name} initialized successfully.")

            if Config.DISABLE_TORRENTS:
                LOGGER.info("Torrents are disabled.")
                return

            if use_rqbit_engine():
                from .rqbit_client import RqbitQbCompatClient

                base_url = _rqbit_api_base()
                api_addr = str(getattr(Config, "RQBIT_API_ADDR", "") or "127.0.0.1:8090").strip()
                listen_port = int(getattr(Config, "RQBIT_LISTEN_PORT", 15026) or 15026)
                persist_dir = str(getattr(Config, "RQBIT_PERSISTENCE_DIR", "") or "configs/rqbit").strip()
                if not ospath.isabs(persist_dir):
                    persist_dir = ospath.join(getcwd(), persist_dir)
                makedirs(persist_dir, exist_ok=True)
                makedirs(ospath.join(getcwd(), "logs"), exist_ok=True)
                makedirs(ospath.join(getcwd(), "downloads"), exist_ok=True)

                if not await _is_rqbit_ready(base_url):
                    for stale in ("qbittorrent-nox",):
                        try:
                            kp = await create_subprocess_exec("pkill", "-9", "-f", stale)
                            await kp.wait()
                        except Exception:
                            pass
                    await sleep(0.5)
                    rqbit_bin = which(str(getattr(Config, "RQBIT_BIN", "") or "rqbit").strip())
                    log_file = open(ospath.join(getcwd(), "logs", "rqbit.log"), "ab")
                    cls._rqbit_proc = await create_subprocess_exec(
                        rqbit_bin,
                        "--http-api-listen-addr",
                        api_addr,
                        "--listen-port",
                        str(listen_port),
                        "--experimental-enable-utp-listen",
                        "--disable-lsd",
                        "server",
                        "start",
                        "--persistence-location",
                        persist_dir,
                        "--fastresume",
                        ospath.join(getcwd(), "downloads"),
                        stdout=log_file,
                        stderr=log_file,
                    )
                    log_file.close()
                    LOGGER.info(f"rqbit started (PID: {cls._rqbit_proc.pid})")
                    for _ in range(30):
                        if await _is_rqbit_ready(base_url):
                            break
                        await sleep(0.5)
                    else:
                        raise RuntimeError(f"rqbit HTTP API did not become ready at {base_url}")

                cls.qbittorrent = RqbitQbCompatClient(
                    base_url,
                    meta_path=ospath.join(persist_dir, "meta.json"),
                )
                LOGGER.info("rqbit (Rust) initialized successfully.")
                return

            is_ready = False
            try:
                await _wait_for_http(
                    "http://127.0.0.1:8090/api/v2/app/version",
                    "qBittorrent Web API",
                    retries=2,
                    delay=0.5,
                )
                is_ready = True
            except Exception:
                pass

            if not is_ready:
                try:
                    kill_proc = await create_subprocess_exec("pkill", "-9", "-f", "qbittorrent-nox")
                    await kill_proc.wait()
                    await sleep(0.5)
                except Exception:
                    pass
                proc = await create_subprocess_exec(
                    _resolve_qbit_binary(),
                    "-d",
                    f"--profile={getcwd()}/configs/qbittorrent",
                )
                LOGGER.info(f"qBittorrent started (PID: {proc.pid})")
                await _wait_for_http(
                    "http://127.0.0.1:8090/api/v2/app/version",
                    "qBittorrent Web API",
                )

            cls.qbittorrent = await create_client("http://localhost:8090/api/v2/")
            cls.qbittorrent = wrap_with_retry(cls.qbittorrent)

        except Exception as e:
            LOGGER.error(f"Error during initialization: {e}")
            await cls.close_all()
            raise

    @classmethod
    async def close_all(cls):
        close_tasks = []
        if cls.aria2:
            close_tasks.append(cls.aria2.close())
            cls.aria2 = None
        if cls.qbittorrent:
            close_tasks.append(cls.qbittorrent.close())
            cls.qbittorrent = None
        if close_tasks:
            await gather(*close_tasks)
        if cls._rqbit_proc is not None and cls._rqbit_proc.returncode is None:
            with suppress(Exception):
                cls._rqbit_proc.terminate()
            cls._rqbit_proc = None

    @classmethod
    async def aria2_remove(cls, download):
        if download.get("status", "") in ["active", "paused", "waiting"]:
            await cls.aria2.forceRemove(download.get("gid", ""))
        else:
            with suppress(Exception):
                await cls.aria2.removeDownloadResult(download.get("gid", ""))

    @classmethod
    async def remove_all(cls):
        await cls.pause_all()
        if cls.qbittorrent:
            try:
                torrents = await cls.qbittorrent.torrents.info()
                hashes = [
                    getattr(t, "hash", "")
                    for t in torrents
                    if "/seeding" not in getattr(t, "save_path", "")
                    and "/seeding" not in getattr(t, "content_path", "")
                ]
                if hashes:
                    await cls.qbittorrent.torrents.delete(hashes, False)
            except Exception as e:
                LOGGER.error(f"Error removing torrents: {e}")
            await cls.aria2.purgeDownloadResult()
        else:
            await gather(
                cls.aria2.purgeDownloadResult(),
            )
        downloads = []
        results = await gather(cls.aria2.tellActive(), cls.aria2.tellWaiting(0, 1000))
        for res in results:
            downloads.extend(res)
        tasks = []
        tasks.extend(
            cls.aria2.forceRemove(download.get("gid")) for download in downloads
        )
        with suppress(Exception):
            await gather(*tasks)

    @classmethod
    async def overall_speed(cls):
        aria2_speed = await cls.aria2.getGlobalStat()
        download_speed = int(aria2_speed.get("downloadSpeed", "0"))
        upload_speed = int(aria2_speed.get("uploadSpeed", "0"))

        if cls.qbittorrent:
            qb_speed = await cls.qbittorrent.transfer.info()
            download_speed += qb_speed.dl_info_speed
            upload_speed += qb_speed.up_info_speed

        return download_speed, upload_speed

    @classmethod
    async def pause_all(cls):
        pause_tasks = [cls.aria2.forcePauseAll()]
        if cls.qbittorrent:
            try:
                torrents = await cls.qbittorrent.torrents.info()
                hashes = [
                    getattr(t, "hash", "")
                    for t in torrents
                    if "/seeding" not in getattr(t, "save_path", "")
                    and "/seeding" not in getattr(t, "content_path", "")
                ]
                if hashes:
                    pause_tasks.append(cls.qbittorrent.torrents.stop(hashes))
            except Exception:
                pass
        await gather(*pause_tasks)

    @classmethod
    async def change_aria2_option(cls, key, value):
        if use_varno_engine() and key in {
            "bt-stop-timeout",
            "pause-metadata",
            "follow-torrent",
            "follow-metalink",
            "seed-ratio",
            "seed-time",
            "max-overall-upload-limit",
        }:
            aria2_options[key] = value
            return
        downloads = []
        results = await gather(cls.aria2.tellActive(), cls.aria2.tellWaiting(0, 1000))
        for res in results:
            downloads.extend(res)
        tasks = [
            cls.aria2.changeOption(download.get("gid"), {key: value})
            for download in downloads
            if download.get("status", "") != "complete"
        ]
        if tasks:
            try:
                await gather(*tasks)
            except Exception as e:
                LOGGER.error(e)
        if key not in ["checksum", "index-out", "out", "pause", "select-file"]:
            await cls.aria2.changeGlobalOption({key: value})
            aria2_options[key] = value


def _clean_aria2_name(name):
    """Remove URL query fragments that can become part of a local filename."""
    value = str(name or "")
    cleaned = value.split("?", 1)[0].strip()
    return cleaned or value


def aria2_name(download_info):
    if "bittorrent" in download_info and download_info["bittorrent"].get("info"):
        return _clean_aria2_name(download_info["bittorrent"]["info"]["name"])
    elif download_info.get("files"):
        if download_info["files"][0]["path"].startswith("[METADATA]"):
            return download_info["files"][0]["path"]
        file_path = download_info["files"][0]["path"]
        dir_path = download_info["dir"]
        if file_path.startswith(dir_path):
            return _clean_aria2_name(Path(file_path[len(dir_path) + 1 :]).parts[0])
        else:
            return _clean_aria2_name(Path(file_path).name)
    else:
        return ""


def is_metadata(download_info):
    return any(
        f["path"].startswith("[METADATA]") for f in download_info.get("files", [])
    )
