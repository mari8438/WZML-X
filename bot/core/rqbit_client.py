"""aioqbt-compatible async client wrapper around rqbit's HTTP API."""

from asyncio import Lock
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from json import dumps, loads
from logging import getLogger
from os import makedirs, path as ospath
from time import time
from urllib.parse import urlencode

from aiohttp import ClientSession, ClientTimeout

LOGGER = getLogger(__name__)

_EPOCH_NEG_ONE = datetime.fromtimestamp(-1, tz=timezone.utc)


def _mbps_to_bps(speed_obj):
    if not isinstance(speed_obj, dict):
        return 0
    val = speed_obj.get("mbps")
    try:
        # rqbit formats Speed.mbps alongside "MiB/s"
        return max(0, int(float(val or 0) * 1024 * 1024))
    except (TypeError, ValueError):
        return 0


def _parse_time_remaining(tr_obj):
    if not isinstance(tr_obj, dict):
        return timedelta(seconds=0)
    dur = tr_obj.get("duration")
    if isinstance(dur, dict):
        secs = dur.get("secs", 0)
        nanos = dur.get("nanos", 0)
        try:
            return timedelta(seconds=float(secs) + float(nanos) / 1e9)
        except (TypeError, ValueError):
            pass
    if isinstance(tr_obj, (int, float)):
        return timedelta(seconds=max(0.0, float(tr_obj)))
    return timedelta(seconds=0)


def _parse_add_form(form_data):
    """Extract fields from aiohttp.FormData built by aioqbt.AddFormBuilder."""
    urls = []
    files = []
    opts = {}
    if hasattr(form_data, "_fields"):
        for type_options, _headers, value in form_data._fields:
            name = type_options.get("name")
            if name == "urls":
                text = value.decode("utf-8", errors="ignore") if isinstance(value, (bytes, bytearray)) else str(value)
                urls.extend(line.strip() for line in text.splitlines() if line.strip())
            elif name == "torrents":
                if isinstance(value, (bytes, bytearray)):
                    files.append(bytes(value))
                elif hasattr(value, "read"):
                    files.append(value.read())
            elif name:
                opts[name] = value
    elif isinstance(form_data, dict):
        if form_data.get("urls"):
            raw = form_data["urls"]
            urls.extend(raw if isinstance(raw, list) else str(raw).splitlines())
        if form_data.get("torrents"):
            raw_t = form_data["torrents"]
            files.extend(raw_t if isinstance(raw_t, list) else [raw_t])
        opts.update(form_data)
    return urls, files, opts


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class RqbitTorrentInfo:
    hash: str
    name: str
    size: int
    total_size: int
    downloaded: int
    uploaded: int
    dlspeed: int
    upspeed: int
    progress: float
    state: str
    num_seeds: int
    num_leechs: int
    ratio: float
    eta: timedelta
    seeding_time: timedelta
    completion_on: datetime
    tags: list = field(default_factory=list)
    save_path: str = ""
    content_path: str = ""
    category: str = ""


@dataclass
class RqbitTorrentFile:
    index: int
    name: str
    size: int
    priority: int
    progress: float = 0.0


@dataclass
class RqbitTransferInfo:
    dl_info_speed: int
    up_info_speed: int


class _TorrentsAPI:
    def __init__(self, parent):
        self._p = parent

    async def add(self, form_data):
        urls, files, opts = _parse_add_form(form_data)
        savepath = str(opts.get("savepath") or "").strip()
        tags_raw = str(opts.get("tags") or "").strip()
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
        start_paused = _as_bool(opts.get("paused")) or _as_bool(opts.get("stopped"))
        ratio_limit = opts.get("ratioLimit")
        seed_time_limit = opts.get("seedingTimeLimit")

        added_hashes = []
        for url in urls:
            res = await self._p._post_torrent(
                url.encode("utf-8"),
                is_url=True,
                output_folder=savepath,
            )
            ih = self._p._record_added(res, tags, savepath, ratio_limit, seed_time_limit)
            if ih:
                added_hashes.append(ih)

        for blob in files:
            res = await self._p._post_torrent(
                blob,
                is_url=False,
                output_folder=savepath,
            )
            ih = self._p._record_added(res, tags, savepath, ratio_limit, seed_time_limit)
            if ih:
                added_hashes.append(ih)

        if start_paused and added_hashes:
            await self.stop(added_hashes)
        return "Ok."

    async def info(self, tag=None, hashes=None, **_kwargs):
        data = await self._p._get_json("/torrents?with_stats=true")
        items = data.get("torrents") or []
        wanted_hashes = {str(h).lower() for h in hashes} if hashes else None
        out = []
        dirty = False
        now = time()
        for entry in items:
            ih = str(entry.get("info_hash") or "").lower()
            if not ih:
                continue
            if wanted_hashes is not None and ih not in wanted_hashes:
                continue
            meta = self._p._meta.get(ih, {})
            tags = list(meta.get("tags") or [])
            if tag is not None and str(tag) not in tags:
                continue

            stats = entry.get("stats") or {}
            rq_state = str(stats.get("state") or "initializing").lower()
            finished = bool(stats.get("finished"))
            total_bytes = int(stats.get("total_bytes") or 0)
            progress_bytes = int(stats.get("progress_bytes") or 0)
            uploaded_bytes = int(stats.get("uploaded_bytes") or 0)
            live = stats.get("live") or {}
            snap = live.get("snapshot") or {}
            peer_stats = snap.get("peer_stats") or {}
            live_peers = int(peer_stats.get("live") or 0)
            seeders = int(peer_stats.get("live_seeders") or 0)
            leechers = max(0, live_peers - seeders)
            dl_speed = _mbps_to_bps(live.get("download_speed"))
            up_speed = _mbps_to_bps(live.get("upload_speed"))
            eta = _parse_time_remaining(live.get("time_remaining"))
            progress = 1.0 if finished else (progress_bytes / total_bytes if total_bytes > 0 else 0.0)

            if rq_state == "error":
                qb_state = "error"
            elif rq_state == "paused":
                qb_state = "stoppedUP" if finished else "stoppedDL"
            elif rq_state == "initializing":
                if total_bytes == 0:
                    qb_state = "metaDL"
                else:
                    qb_state = "checkingUP" if finished else "checkingDL"
            elif finished:
                if not meta.get("completion_on"):
                    meta["completion_on"] = int(now)
                    meta["seeding_started_on"] = int(now)
                    self._p._meta[ih] = meta
                    dirty = True
                qb_state = "uploading" if up_speed > 0 else "stalledUP"
            else:
                qb_state = "downloading" if dl_speed > 0 else "stalledDL"

            if finished and meta.get("completion_on"):
                comp_dt = datetime.fromtimestamp(int(meta["completion_on"]), tz=timezone.utc)
                seed_secs = max(0, int(now - int(meta.get("seeding_started_on") or meta["completion_on"])))
            else:
                comp_dt = _EPOCH_NEG_ONE
                seed_secs = 0

            name = str(entry.get("name") or ih)
            save_path = str(meta.get("save_path") or entry.get("output_folder") or "")
            content_path = ospath.join(save_path, name) if save_path and name else save_path
            ratio = (uploaded_bytes / total_bytes) if total_bytes > 0 else 0.0

            out.append(
                RqbitTorrentInfo(
                    hash=ih,
                    name=name,
                    size=total_bytes,
                    total_size=total_bytes,
                    downloaded=progress_bytes,
                    uploaded=uploaded_bytes,
                    dlspeed=dl_speed,
                    upspeed=up_speed,
                    progress=min(1.0, max(0.0, progress)),
                    state=qb_state,
                    num_seeds=seeders,
                    num_leechs=leechers,
                    ratio=ratio,
                    eta=eta,
                    seeding_time=timedelta(seconds=seed_secs),
                    completion_on=comp_dt,
                    tags=tags,
                    save_path=save_path,
                    content_path=content_path,
                )
            )
        if dirty:
            self._p._save_meta()
        return out

    async def files(self, hash_):
        ih = str(hash_).lower()
        details = await self._p._get_json(f"/torrents/{ih}")
        raw_files = details.get("files") or []
        stats = details.get("stats") or {}
        file_progress = stats.get("file_progress") or []
        out = []
        for idx, f in enumerate(raw_files):
            length = int(f.get("length") or 0)
            done = int(file_progress[idx]) if idx < len(file_progress) else 0
            prog = (done / length) if length > 0 else 1.0
            out.append(
                RqbitTorrentFile(
                    index=idx,
                    name=str(f.get("name") or ""),
                    size=length,
                    priority=1 if f.get("included", True) else 0,
                    progress=min(1.0, max(0.0, prog)),
                )
            )
        return out

    async def file_prio(self, hash, id, priority):
        ih = str(hash).lower()
        target_ids = [int(x) for x in (id if isinstance(id, (list, tuple, set)) else [id])]
        details = await self._p._get_json(f"/torrents/{ih}")
        raw_files = details.get("files") or []
        included = {idx for idx, f in enumerate(raw_files) if f.get("included", True)}
        if int(priority) == 0:
            included.difference_update(target_ids)
        else:
            included.update(target_ids)
        if not included and raw_files:
            LOGGER.warning("rqbit requires at least one file selected; keeping torrent paused or leaving selection unchanged.")
            return
        await self._p._post_json(
            f"/torrents/{ih}/update_only_files",
            {"only_files": sorted(included)},
        )

    async def start(self, hashes):
        for h in hashes or []:
            await self._p._post_json(f"/torrents/{str(h).lower()}/start")

    async def stop(self, hashes):
        for h in hashes or []:
            await self._p._post_json(f"/torrents/{str(h).lower()}/pause")

    async def pause(self, hashes):
        await self.stop(hashes)

    async def delete(self, hashes, delete_files=False):
        action = "delete" if delete_files else "forget"
        for h in hashes or []:
            ih = str(h).lower()
            try:
                await self._p._post_json(f"/torrents/{ih}/{action}")
            except Exception as err:
                LOGGER.warning("rqbit %s failed for %s: %s", action, ih, err)
            self._p._meta.pop(ih, None)
        self._p._save_meta()

    async def delete_tags(self, tags):
        drop = {str(t) for t in (tags or [])}
        if not drop:
            return
        changed = False
        for meta in self._p._meta.values():
            old = meta.get("tags") or []
            new = [t for t in old if t not in drop]
            if new != old:
                meta["tags"] = new
                changed = True
        if changed:
            self._p._save_meta()

    async def recheck(self, _hashes):
        return None

    async def reannounce(self, _hashes):
        return None

    async def set_upload_limit(self, _hashes, limit):
        try:
            bps = int(limit or 0)
            if bps <= 0:
                await self._p.app.set_preferences({"up_limit": 0})
            else:
                await self._p.app.set_preferences({"up_limit": bps})
        except Exception as err:
            LOGGER.debug("rqbit upload limit update skipped: %s", err)

    async def rename_file(self, **_kwargs):
        raise NotImplementedError("File rename is not supported by rqbit.")

    async def rename_folder(self, **_kwargs):
        raise NotImplementedError("Folder rename is not supported by rqbit.")


class _AppAPI:
    def __init__(self, parent):
        self._p = parent

    async def preferences(self):
        limits = await self._p._get_json("/torrents/limits")
        prefs = dict(self._p._prefs_cache)
        prefs["dl_limit"] = int(limits.get("download_bps") or 0)
        prefs["up_limit"] = int(limits.get("upload_bps") or 0)
        return prefs

    async def set_preferences(self, prefs):
        if not isinstance(prefs, dict):
            return
        self._p._prefs_cache.update(prefs)
        payload = {}
        if "dl_limit" in prefs:
            v = int(prefs["dl_limit"] or 0)
            payload["download_bps"] = v if v > 0 else None
        if "up_limit" in prefs:
            v = int(prefs["up_limit"] or 0)
            payload["upload_bps"] = v if v > 0 else None
        if payload:
            current = await self._p._get_json("/torrents/limits")
            merged = {
                "download_bps": payload.get("download_bps", current.get("download_bps")),
                "upload_bps": payload.get("upload_bps", current.get("upload_bps")),
            }
            await self._p._post_json("/torrents/limits", merged)


class _TransferAPI:
    def __init__(self, parent):
        self._p = parent

    async def info(self):
        stats = await self._p._get_json("/stats")
        return RqbitTransferInfo(
            dl_info_speed=_mbps_to_bps(stats.get("download_speed")),
            up_info_speed=_mbps_to_bps(stats.get("upload_speed")),
        )


class _SearchAPI:
    async def plugins(self):
        return []

    async def install_plugin(self, *_args, **_kwargs):
        return None

    async def uninstall_plugin(self, *_args, **_kwargs):
        return None

    async def start(self, *_args, **_kwargs):
        raise RuntimeError("qBittorrent search plugins are unavailable while rqbit is active (USE_RQBIT=True).")

    async def status(self, *_args, **_kwargs):
        return []

    async def results(self, *_args, **_kwargs):
        return type("Results", (), {"results": [], "total": 0})()

    async def delete(self, *_args, **_kwargs):
        return None


class RqbitQbCompatClient:
    """Drop-in aioqbt-compatible client backed by rqbit's HTTP API."""

    # Compatible with aioqbt.api.AddFormBuilder.with_client(...)
    client_version = (5, 0, 0, 0)
    api_version = (2, 11, 0)

    def __init__(self, base_url="http://127.0.0.1:8090", meta_path="configs/rqbit/meta.json"):
        self.base_url = base_url.rstrip("/")
        self._meta_path = meta_path
        self._meta = self._load_meta()
        self._prefs_cache = {}
        self._session = None
        self._lock = Lock()
        self.torrents = _TorrentsAPI(self)
        self.app = _AppAPI(self)
        self.transfer = _TransferAPI(self)
        self.search = _SearchAPI()

    def _load_meta(self):
        try:
            if ospath.isfile(self._meta_path):
                with open(self._meta_path, "r", encoding="utf-8") as f:
                    data = loads(f.read())
                if isinstance(data, dict):
                    return data
        except Exception as err:
            LOGGER.warning("Failed to load rqbit meta cache: %s", err)
        return {}

    def _save_meta(self):
        try:
            parent = ospath.dirname(self._meta_path)
            if parent:
                makedirs(parent, exist_ok=True)
            with open(self._meta_path, "w", encoding="utf-8") as f:
                f.write(dumps(self._meta))
        except Exception as err:
            LOGGER.warning("Failed to save rqbit meta cache: %s", err)

    def _record_added(self, res, tags, save_path, ratio_limit=None, seed_time_limit=None):
        details = res.get("details") or {}
        ih = str(details.get("info_hash") or "").lower()
        if not ih:
            return ""
        self._meta[ih] = {
            "tags": list(tags),
            "save_path": save_path or str(res.get("output_folder") or ""),
            "added_on": int(time()),
            "completion_on": 0,
            "seeding_started_on": 0,
            "ratio_limit": ratio_limit,
            "seeding_time_limit": seed_time_limit,
        }
        self._save_meta()
        return ih

    async def _ensure_session(self):
        async with self._lock:
            if self._session is None or self._session.closed:
                self._session = ClientSession(
                    timeout=ClientTimeout(total=300, sock_connect=10, sock_read=300)
                )
            return self._session

    async def _get_json(self, path):
        session = await self._ensure_session()
        async with session.get(f"{self.base_url}{path}") as resp:
            if resp.status >= 400:
                body = await resp.text()
                raise RuntimeError(f"rqbit GET {path} HTTP {resp.status}: {body[:300]}")
            return await resp.json()

    async def _post_json(self, path, payload=None):
        session = await self._ensure_session()
        kwargs = {"json": payload} if payload is not None else {}
        async with session.post(f"{self.base_url}{path}", **kwargs) as resp:
            if resp.status >= 400:
                body = await resp.text()
                raise RuntimeError(f"rqbit POST {path} HTTP {resp.status}: {body[:300]}")
            text = await resp.text()
            return loads(text) if text.strip() else {}

    async def _post_torrent(self, body_bytes, *, is_url, output_folder=""):
        params = {"overwrite": "true", "is_url": "true" if is_url else "false"}
        if output_folder:
            params["output_folder"] = output_folder
        query = urlencode(params)
        session = await self._ensure_session()
        content_type = "text/plain" if is_url else "application/octet-stream"
        async with session.post(
            f"{self.base_url}/torrents?{query}",
            data=body_bytes,
            headers={"Content-Type": content_type},
        ) as resp:
            if resp.status >= 400:
                body = await resp.text()
                raise RuntimeError(f"rqbit POST /torrents HTTP {resp.status}: {body[:400]}")
            return await resp.json()

    async def close(self):
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None
