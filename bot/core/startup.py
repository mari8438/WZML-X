from asyncio import create_subprocess_exec, gather, sleep
from importlib import import_module
from os import environ, path as ospath, getenv
from sys import executable

from aiofiles import open as aiopen
from aiofiles.os import makedirs, remove, path as aiopath
from aioshutil import rmtree


from .. import (
    LOGGER,
    aria2_options,
    auth_chats,
    categories_dict,
    drives_ids,
    drives_names,
    index_urls,
    list_drives_dict,
    shortener_dict,
    var_list,
    user_data,
    excluded_extensions,
    nzb_options,
    qbit_options,
    rss_dict,
    sabnzbd_client,
    sudo_users,
)
from ..helper.ext_utils.bot_utils import derive_service_password
from ..helper.ext_utils.db_handler import database
from .config_manager import Config, BinConfig
from .tg_client import TgClient, db_partition_id
from .torrent_manager import TorrentManager


def _qbit_password():
    return derive_service_password(
        (Config.BOT_TOKEN or "").split(":", 1)[0] or "0",
        "qbit",
    )


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


ARIA2_DOWNLOAD_ONLY_PERF_KEYS = {
    "continue",
    "max-connection-per-server",
    "split",
    "min-split-size",
    "seed-ratio",
    "seed-time",
    "timeout",
    "retry-wait",
}


def _aria2_global_performance_options():
    from .torrent_manager import use_varno_engine

    opts = {
        "max-concurrent-downloads": str(
            max(1, _safe_int(Config.ARIA2_MAX_CONCURRENT_DOWNLOADS, 4))
        ),
        "max-overall-download-limit": str(Config.ARIA2_MAX_OVERALL_DOWNLOAD_LIMIT or "0"),
    }
    if not use_varno_engine():
        opts["max-overall-upload-limit"] = str(Config.ARIA2_MAX_OVERALL_UPLOAD_LIMIT or "1M")
    return opts


def aria2_download_performance_options():
    from .torrent_manager import use_varno_engine

    opts = {
        "continue": "true",
        "max-connection-per-server": str(
            max(1, _safe_int(Config.ARIA2_MAX_CONNECTION_PER_SERVER, 16))
        ),
        "split": str(max(1, _safe_int(Config.ARIA2_SPLIT, 16))),
        "min-split-size": str(Config.ARIA2_MIN_SPLIT_SIZE or "1M"),
        "timeout": "60",
        "retry-wait": "5",
    }
    if not use_varno_engine():
        opts["seed-ratio"] = "0"
        opts["seed-time"] = "0"
    return opts


def _strip_download_only_aria2_options(options):
    for key in ARIA2_DOWNLOAD_ONLY_PERF_KEYS:
        options.pop(key, None)
    return options


async def _start_background_process(component, cmd, *, env=None, must_keep_running=True):
    proc = await create_subprocess_exec(*cmd, env=env)
    await sleep(1)
    if proc.returncode is None:
        LOGGER.info(
            f"{component} started successfully. command={' '.join(cmd)!r} pid={proc.pid}"
        )
        return proc

    msg = (
        f"{component} exited during startup. command={' '.join(cmd)!r} "
        f"exit_code={proc.returncode}. "
    )
    if must_keep_running:
        LOGGER.error(
            msg
            + "Suggested fix: check the command output above, verify the port is free, "
            "and rebuild the image if dependencies changed."
        )
        raise RuntimeError(msg)

    if proc.returncode == 0:
        LOGGER.info(f"{component} exited normally during startup. command={' '.join(cmd)!r}")
    else:
        LOGGER.warning(
            msg
            + "Continuing because this helper is optional. Suggested fix: check "
            "BASE_URL/PORT configuration if keepalive pings are expected."
        )
    return proc


PUBLIC_TRACKERS_LIST = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
    "http://tracker.openbittorrent.com:80/announce",
    "udp://explodie.org:6969/announce",
    "udp://9.rarbg.to:2920/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://tracker.pomf.se:80/announce",
    "udp://tracker.coppersurfer.tk:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
]


def _qbit_performance_options():
    return {
        "listen_port": 15026,
        "async_io_threads": 4,
        "disk_cache": 384,
        "disk_cache_ttl": 60,
        "socket_receive_buffer_size": 1048576,
        "socket_send_buffer_size": 1048576,
        "send_buffer_watermark": 10240,
        "send_buffer_low_watermark": 1024,
        "utp_tcp_mixed_mode": 1,
        "enable_coalesce_read_write": True,
        "preallocate_all": False,
        "resolve_peer_countries": False,
        "max_connec": 500,
        "max_connec_per_torrent": 150,
        "max_uploads": 50,
        "max_uploads_per_torrent": 20,
        "announce_to_all_tiers": True,
        "announce_to_all_trackers": True,
        "add_trackers_enabled": True,
        "add_trackers": "\n".join(PUBLIC_TRACKERS_LIST),
    }


async def update_qb_options():
    from .torrent_manager import use_rqbit_engine

    if use_rqbit_engine():
        LOGGER.info("Get rqbit options from server")
        if not TorrentManager.qbittorrent:
            LOGGER.warning("rqbit is not initialized. Skipping rqbit options update.")
            return
        opt = await TorrentManager.qbittorrent.app.preferences()
        qbit_options.update(opt)
        up_limit = getattr(Config, "QBIT_UPLOAD_LIMIT", 0) or 0
        await TorrentManager.qbittorrent.app.set_preferences({"up_limit": up_limit})
        return
    LOGGER.info("Get qBittorrent options from server")
    pwd = _qbit_password()
    perf = _qbit_performance_options()
    if not TorrentManager.qbittorrent:
        LOGGER.warning(
            "qBittorrent is not initialized. Skipping qBittorrent options update."
        )
        return
    if not qbit_options:
        opt = await TorrentManager.qbittorrent.app.preferences()
        qbit_options.update(opt)
        for k in list(qbit_options.keys()):
            if k.startswith("rss"):
                del qbit_options[k]
        qbit_options["web_ui_password"] = pwd
        qbit_options.update(perf)
        qbit_options["bypass_auth_subnet_whitelist_enabled"] = True
        qbit_options["bypass_auth_subnet_whitelist"] = "172.16.0.0/12, 127.0.0.1/32, 10.0.0.0/8"
        await TorrentManager.qbittorrent.app.set_preferences(qbit_options)
    else:
        if qbit_options.get("web_ui_password") in ("admin", "admin1", ""):
            qbit_options["web_ui_password"] = pwd
        qbit_options.update(perf)
        qbit_options["bypass_auth_subnet_whitelist_enabled"] = True
        qbit_options["bypass_auth_subnet_whitelist"] = "172.16.0.0/12, 127.0.0.1/32, 10.0.0.0/8"
        await TorrentManager.qbittorrent.app.set_preferences(qbit_options)


async def update_aria2_options():
    from .torrent_manager import use_varno_engine

    varno_active = use_varno_engine()
    LOGGER.info(f"Get {'Varno' if varno_active else 'aria2'} options from server")
    perf_options = _aria2_global_performance_options()
    if not aria2_options:
        op = await TorrentManager.aria2.getGlobalOption()
        aria2_options.update(op)
        _strip_download_only_aria2_options(aria2_options)
        aria2_options.update(perf_options)
        await TorrentManager.aria2.changeGlobalOption(perf_options)
    else:
        _strip_download_only_aria2_options(aria2_options)
        aria2_options.update(perf_options)
        if varno_active:
            await TorrentManager.aria2.changeGlobalOption(perf_options)
        else:
            await TorrentManager.aria2.changeGlobalOption(aria2_options)


async def update_nzb_options():
    if Config.DISABLE_NZB or not Config.USENET_SERVERS:
        return
    LOGGER.info("Get SABnzbd options from server")
    retries = 10
    for i in range(retries):
        try:
            no = (await sabnzbd_client.get_config())["config"]["misc"]
            nzb_options.update(no)
            break
        except Exception as e:
            if i == retries - 1:
                LOGGER.error(
                    f"Failed to get SABnzbd options after {retries} retries: {e}"
                )
                return
            LOGGER.warning(f"SABnzbd not ready, retrying ({i + 1}/{retries}): {e}")
            await sleep(2)


async def load_settings():
    if not Config.DATABASE_URL:
        return
    for p in ["thumbnails", "tokens", "rclone"]:
        if await aiopath.exists(p):
            await rmtree(p, ignore_errors=True)
    await database.connect()
    if database.db is not None:
        if TgClient.PARTITION:
            PART = str(TgClient.PARTITION)
        else:
            BOT_ID = Config.BOT_TOKEN.split(":", 1)[0]
            PART = db_partition_id(BOT_ID)
            TgClient.PARTITION = PART
        deploy_filter = {"_id": PART}
        try:
            settings = import_module("config")
            config_file = {
                key: value.strip() if isinstance(value, str) else value
                for key, value in vars(settings).items()
                if not key.startswith("__")
            }
        except ModuleNotFoundError:
            config_file = {}
        config_file.update(
            {
                key: value.strip() if isinstance(value, str) else value
                for key, value in environ.items()
                if key in var_list
            }
        )

        old_config = await database.db.settings.deployConfig.find_one(
            deploy_filter, {"_id": 0}
        )

        legacy_part = str(Config.BOT_TOKEN.split(":", 1)[0])
        legacy_user_exists = None
        legacy_rss_exists = None
        if legacy_part != PART:
            legacy_user_exists, legacy_rss_exists = await gather(
                database.db.users[legacy_part].find_one(),
                database.db.rss[legacy_part].find_one(),
            )

        results = await gather(
            database.db.settings.config.find_one(deploy_filter, {"_id": 0}),
            database.db.settings.files.find_one(deploy_filter, {"_id": 0}),
            database.db.settings.aria2c.find_one(deploy_filter, {"_id": 0}),
            database.db.settings.qbittorrent.find_one(deploy_filter, {"_id": 0})
            if not Config.DISABLE_TORRENTS
            else sleep(0),
            database.db.settings.nzb.find_one(deploy_filter, {"_id": 0}),
            database.db.users[PART].find_one(),
            database.db.rss[PART].find_one(),
        )

        (
            config_dict,
            pf_dict,
            a2c_options,
            qbit_opt,
            nzb_opt,
            user_exists,
            rss_exists,
        ) = results

        if legacy_part != PART:
            legacy_filter = {"_id": legacy_part}
            legacy_results = await gather(
                database.db.settings.config.find_one(legacy_filter, {"_id": 0})
                if not config_dict
                else sleep(0),
                database.db.settings.files.find_one(legacy_filter, {"_id": 0})
                if not pf_dict
                else sleep(0),
                database.db.settings.aria2c.find_one(legacy_filter, {"_id": 0})
                if not a2c_options
                else sleep(0),
                database.db.settings.qbittorrent.find_one(legacy_filter, {"_id": 0})
                if not qbit_opt and not Config.DISABLE_TORRENTS
                else sleep(0),
                database.db.settings.nzb.find_one(legacy_filter, {"_id": 0})
                if not nzb_opt
                else sleep(0),
            )
            (
                legacy_config,
                legacy_files,
                legacy_aria2,
                legacy_qbit,
                legacy_nzb,
            ) = legacy_results
            if legacy_config:
                LOGGER.info("Migrating legacy saved Config collection to current MongoDB partition")
                config_dict = legacy_config
            if legacy_files:
                pf_dict = legacy_files
            if legacy_aria2:
                a2c_options = legacy_aria2
            if legacy_qbit:
                qbit_opt = legacy_qbit
            if legacy_nzb:
                nzb_opt = legacy_nzb

        if old_config is None:
            await database.db.settings.deployConfig.replace_one(
                deploy_filter, config_file, upsert=True
            )
            config_dict = config_dict or {}
            for k, v in config_file.items():
                if v is not None:
                    config_dict.setdefault(k, v)
        elif old_config != config_file:
            LOGGER.info(
                "Updating.. Deploy Config changed, merging new config.py values"
            )
            config_dict = config_dict or {}
            for k, v in config_file.items():
                if k not in old_config or old_config.get(k) != v:
                    if v is not None:
                        config_dict[k] = v
            await database.db.settings.deployConfig.replace_one(
                deploy_filter, config_file, upsert=True
            )
        else:
            LOGGER.info("Updating.. Saved Config imported from MongoDB")
            config_dict = config_dict or {}

        if config_dict:
            Config.load_dict(config_dict)

        # Keep HappyFappy credentials and the personal announce URL server-only.
        # They must override MongoDB's older/blank values without being persisted.
        for secret_key in (
            "HAPPYFAPPY_USERNAME",
            "HAPPYFAPPY_PASSWORD",
            "HAPPYFAPPY_ANNOUNCE_URL",
            "HAPPYFAPPY_COOKIE_FILE",
            "HAPPYFAPPY_CATEGORY",
            "HAPPYFAPPY_TAGS",
            "HAPPYFAPPY_ANONYMOUS",
            "HAPPYFAPPY_AUTO_UPLOAD",
        ):
            if secret_value := environ.get(secret_key):
                Config.set(secret_key, secret_value)
        if not getattr(Config, "HAPPYFAPPY_COOKIE_FILE", ""):
            Config.set("HAPPYFAPPY_COOKIE_FILE", "/usr/src/app/secrets/happyfappy.cookies.txt")
        # Keep create-torrent sources on the persistent Docker-mounted volume.
        storage_dir = str(getattr(Config, "CTORRENT_STORAGE_DIR", "") or "")
        if storage_dir.startswith("/root/") or storage_dir == "/downloads":
            Config.set("CTORRENT_STORAGE_DIR", "/usr/src/app/torrents/seeding")

        if pf_dict:
            for key, value in pf_dict.items():
                if value:
                    file_ = key.replace("__", ".")
                    async with aiopen(file_, "wb+") as f:
                        await f.write(value)

        if a2c_options:
            aria2_options.update(a2c_options)

        if qbit_opt:
            qbit_options.update(qbit_opt)

        if nzb_opt:
            if await aiopath.exists("configs/sabnzbd/SABnzbd.ini.bak"):
                await remove("configs/sabnzbd/SABnzbd.ini.bak")
            for key, value in nzb_opt.items():
                if value:
                    file_ = key.replace("__", ".")
                    async with aiopen(f"configs/sabnzbd/{file_}", "wb+") as f:
                        await f.write(value)
            LOGGER.info("Loaded.. Sabnzbd Data from MongoDB")

        if user_exists:
            rows = database.db.users[PART].find({})
        elif legacy_user_exists:
            LOGGER.info("Migrating legacy Users Data collection to current MongoDB partition")
            rows = database.db.users[legacy_part].find({})
        else:
            rows = None
        if rows is not None:
            async for row in rows:
                uid = row["_id"]
                del row["_id"]
                paths = {
                    "THUMBNAIL": f"thumbnails/{uid}.jpg",
                    "THUMBNAIL_LANDSCAPE": f"thumbnails/{uid}_landscape.jpg",
                    "THUMBNAIL_POSTER": f"thumbnails/{uid}_poster.jpg",
                    "RCLONE_CONFIG": f"rclone/{uid}.conf",
                    "TOKEN_PICKLE": f"tokens/{uid}.pickle",
                    "USER_COOKIE_FILE": f"cookies/{uid}/cookies.txt",
                }

                async def save_file(file_path, content):
                    dir_path = ospath.dirname(file_path)
                    if not await aiopath.exists(dir_path):
                        await makedirs(dir_path)
                    if file_path.startswith("cookies/") and file_path.endswith(".txt"):
                        async with aiopen(file_path, "wb") as f:
                            if isinstance(content, str):
                                content = content.encode("utf-8")
                            await f.write(content)
                    else:
                        async with aiopen(file_path, "wb+") as f:
                            if isinstance(content, str):
                                content = content.encode("utf-8")
                            await f.write(content)

                for key, path in paths.items():
                    if row.get(key):
                        await save_file(path, row[key])
                        row[key] = path
                user_data[uid] = row
                if legacy_user_exists:
                    await database.update_user_data(uid)
            LOGGER.info("Users Data has been imported from MongoDB")

        seed_settings_file = "configs/user_settings_8814651149.json"
        if await aiopath.exists(seed_settings_file):
            try:
                from json import loads
                async with aiopen(seed_settings_file, "r", encoding="utf-8") as f:
                    content = await f.read()
                    data = loads(content)
                    seed_uid = data.get("user_id", 8814651149)
                    settings = data.get("settings", {})
                    if seed_uid not in user_data:
                        user_data[seed_uid] = settings
                    else:
                        for k, v in settings.items():
                            user_data[seed_uid].setdefault(k, v)
                    LOGGER.info(f"Loaded bundled user settings for user {seed_uid}")
            except Exception as e:
                LOGGER.warning(f"Failed to load bundled user settings from {seed_settings_file}: {e}")


        if rss_exists:
            rows = database.db.rss[PART].find({})
        elif legacy_rss_exists:
            LOGGER.info("Migrating legacy RSS Data collection to current MongoDB partition")
            rows = database.db.rss[legacy_part].find({})
        else:
            rows = None
        if rows is not None:
            async for row in rows:
                user_id = row["_id"]
                del row["_id"]
                rss_dict[user_id] = row
                if legacy_rss_exists:
                    await database.rss_update(user_id)
            LOGGER.info("RSS data has been imported from MongoDB")


async def save_settings():
    if database.db is None:
        return
    config_file = Config.get_all()
    if TgClient.PARTITION:
        PART = str(TgClient.PARTITION)
    else:
        PART = db_partition_id(TgClient.ID)
        TgClient.PARTITION = PART
    deploy_filter = {"_id": PART}
    await database.db.settings.config.update_one(
        deploy_filter, {"$set": config_file}, upsert=True
    )
    if await database.db.settings.aria2c.find_one(deploy_filter) is None:
        await database.db.settings.aria2c.update_one(
            deploy_filter, {"$set": aria2_options}, upsert=True
        )
    if await database.db.settings.qbittorrent.find_one(deploy_filter) is None:
        await database.save_qbit_settings()
    if await database.db.settings.nzb.find_one(deploy_filter) is None:
        async with aiopen("configs/sabnzbd/SABnzbd.ini", "rb+") as pf:
            nzb_conf = await pf.read()
        await database.db.settings.nzb.update_one(
            deploy_filter, {"$set": {"SABnzbd__ini": nzb_conf}}, upsert=True
        )


async def update_variables():
    if (
        Config.LEECH_SPLIT_SIZE > TgClient.MAX_SPLIT_SIZE
        or Config.LEECH_SPLIT_SIZE == 2097152000
        or not Config.LEECH_SPLIT_SIZE
    ):
        Config.LEECH_SPLIT_SIZE = TgClient.MAX_SPLIT_SIZE

    if Config.AUTHORIZED_CHATS:
        aid = Config.AUTHORIZED_CHATS.split()
        for id_ in aid:
            chat_id, *thread_ids = id_.split("|")
            chat_id = int(chat_id.strip())
            if thread_ids:
                thread_ids = list(map(lambda x: int(x.strip()), thread_ids))
                auth_chats[chat_id] = thread_ids
            else:
                auth_chats[chat_id] = []

    if Config.SUDO_USERS:
        aid = Config.SUDO_USERS.split()
        for id_ in aid:
            sudo_users.append(int(id_.strip()))

    if Config.EXCLUDED_EXTENSIONS:
        fx = Config.EXCLUDED_EXTENSIONS.split()
        for x in fx:
            x = x.lstrip(".")
            excluded_extensions.append(x.strip().lower())

    if Config.GDRIVE_ID:
        drives_names.append("Main")
        drives_ids.append(Config.GDRIVE_ID)
        index_urls.append(Config.INDEX_URL)
        list_drives_dict["Main"] = {
            "drive_id": Config.GDRIVE_ID,
            "index_link": Config.INDEX_URL,
        }
        categories_dict["Root"] = {
            "drive_id": Config.GDRIVE_ID,
            "index_link": Config.INDEX_URL,
        }

    if not Config.IMDB_TEMPLATE:
        Config.IMDB_TEMPLATE = """
<b>Title: </b> {title} [{year}]
<b>Also Known As:</b> {aka}
<b>Rating ⭐️:</b> <i>{rating}</i>
<b>Release Info: </b> <a href="{url_releaseinfo}">{release_date}</a>
<b>Genre: </b>{genres}
<b>IMDb URL:</b> {url}
<b>Language: </b>{languages}
<b>Country of Origin : </b> {countries}

<b>Story Line: </b><code>{plot}</code>

<a href="{url_cast}">Read More ...</a>"""

    if await aiopath.exists("list_drives.txt"):
        async with aiopen("list_drives.txt", "r+") as f:
            lines = await f.readlines()
            for line in lines:
                temp = line.split()
                drives_ids.append(temp[1])
                drives_names.append(temp[0].replace("_", " "))
                if len(temp) > 2:
                    index_urls.append(temp[2])
                else:
                    index_urls.append("")

                sep = 2 if temp[-1].startswith("http") else 1
                tmp = line.strip().rsplit(maxsplit=sep)
                name = "Main Custom" if tmp[0].casefold() == "Main" else tmp[0]
                list_drives_dict[name] = {
                    "drive_id": tmp[1],
                    "index_link": (tmp[2] if sep == 2 else ""),
                }

    if await aiopath.exists("shortener.txt"):
        async with aiopen("shortener.txt", "r+") as f:
            lines = await f.readlines()
            for line in lines:
                temp = line.strip().split()
                if len(temp) == 2:
                    shortener_dict[temp[0]] = temp[1]

    if await aiopath.exists("categories.txt"):
        async with aiopen("categories.txt", "r+") as f:
            lines = await f.readlines()
            for line in lines:
                sep = 2 if line.strip().split()[-1].startswith("http") else 1
                temp = line.strip().rsplit(maxsplit=sep)
                name = "Root Custom" if temp[0].casefold() == "Root" else temp[0]
                categories_dict[name] = {
                    "drive_id": temp[1],
                    "index_link": (temp[2] if sep == 2 else ""),
                }


async def load_configurations():
    if not await aiopath.exists(".netrc"):
        async with aiopen(".netrc", "w"):
            pass

    from bot import service_cores

    from os import access, W_OK
    from .torrent_manager import get_varno_rpc_secret, use_varno_engine

    await (await create_subprocess_exec("chmod", "600", ".netrc")).wait()
    if await aiopath.exists("/root") and access("/root", W_OK):
        await (await create_subprocess_exec("cp", ".netrc", "/root/.netrc")).wait()
    await (await create_subprocess_exec("chmod", "+x", "setpkgs.sh")).wait()

    svc_env = dict(environ)
    if use_varno_engine():
        svc_env["USE_VARNO"] = "true"
        svc_env["VARNO_BIN"] = str(getattr(Config, "VARNO_BIN", "") or "varno").strip()
        svc_env["VARNO_RPC_SECRET"] = get_varno_rpc_secret()
    else:
        svc_env["USE_VARNO"] = "false"

    cmd = [
        "./setpkgs.sh",
        BinConfig.ARIA2_NAME,
        service_cores or "",
        str(Config.CPU_LIMIT),
    ]
    if not Config.DISABLE_NZB:
        cmd.append(BinConfig.SABNZBD_NAME)
    proc = await create_subprocess_exec(*cmd, env=svc_env)
    return_code = await proc.wait()
    if return_code != 0:
        cmd_display = " ".join(cmd)
        LOGGER.error(
            "Service bootstrap failed: component=download-services "
            f"command={cmd_display!r} exit_code={return_code}. "
            "Check the preceding [services] log line for the exact daemon or "
            "readiness check that failed. Common fixes: verify SABnzbd config "
            "when NZB is enabled, ensure ports 6800/8070 are free, and rebuild "
            "the image after Dockerfile changes."
        )
        raise RuntimeError(
            f"download-services bootstrap failed with exit code {return_code}: {cmd_display}"
        )

    if await aiopath.exists("cfg.zip"):
        if await aiopath.exists("/JDownloader/cfg"):
            await rmtree("/JDownloader/cfg", ignore_errors=True)
        await (
            await create_subprocess_exec("7z", "x", "cfg.zip", "-o/JDownloader")
        ).wait()

    if await aiopath.exists("accounts.zip"):
        if await aiopath.exists("accounts"):
            await rmtree("accounts", ignore_errors=True)
        await (
            await create_subprocess_exec(
                "7z", "x", "-o.", "-aoa", "accounts.zip", "accounts/*.json"
            )
        ).wait()
        await (await create_subprocess_exec("chmod", "-R", "777", "accounts")).wait()
        await remove("accounts.zip")

    if getattr(Config, "USE_AURAGRAM", False):
        try:
            from ..helper.mirror_leech_utils.upload_utils.auragram_client import AuragramClient

            if await AuragramClient.ensure_running():
                warmup_tasks = []
                if Config.BOT_TOKEN:
                    warmup_tasks.append(AuragramClient.warmup("bot", Config.BOT_TOKEN))
                if Config.USER_SESSION_STRING:
                    warmup_tasks.append(AuragramClient.warmup("user", Config.USER_SESSION_STRING))
                if warmup_tasks:
                    await gather(*warmup_tasks, return_exceptions=True)
        except Exception as e:
            LOGGER.warning(f"Auragram warm-up skipped (will fall back to wzgram): {e}")

    if not await aiopath.exists("accounts"):
        Config.USE_SERVICE_ACCOUNTS = False

    await TorrentManager.initiate()

    if Config.DISABLE_TORRENTS:
        LOGGER.info("Torrents are disabled. Skipping qBittorrent initialization.")
    else:
        try:
            await TorrentManager.qbittorrent.app.set_preferences(qbit_options)
        except Exception as e:
            LOGGER.error(f"Failed to configure qBittorrent: {e}")

    PORT = getenv("PORT", "") or "8080"
    if PORT:
        access_pwd = getenv("WEB_ACCESS_PASSWORD", "") or Config.WEB_ACCESS_PASSWORD
        if not access_pwd:
            from secrets import token_bytes

            access_pwd = token_bytes(32).hex()
            Config.WEB_ACCESS_PASSWORD = access_pwd
        web_env = {**environ, "WEB_ACCESS_PASSWORD": access_pwd}
        await _start_background_process(
            "web-server",
            [
                "gunicorn",
                "-k",
                "uvicorn.workers.UvicornWorker",
                "-w",
                "1",
                "web.wserver:app",
                "--bind",
                f"0.0.0.0:{PORT}",
            ],
            env=web_env,
        )
        await _start_background_process(
            "cron-keepalive",
            [executable, "cron_boot.py"],
            must_keep_running=False,
        )

    from ..helper.ext_utils.tunnel_monitor import apply_tunnel_url_once

    await apply_tunnel_url_once()
