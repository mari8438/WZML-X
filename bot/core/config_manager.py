from ast import literal_eval
from importlib import import_module
from os import getenv


def bin_name(index):
    standard_bins = (
        "aria2c",
        "qbittorrent-nox",
        "ffmpeg",
        "rclone",
        "sabnzbdplus",
        "mkvmerge",
    )
    return standard_bins[index]


class Config:
    TNPSC_OWNER_USER_ID = 0
    TNPSC_PRIVATE_MODE = True
    TNPSC_EXAM_DATE = "2026-12-20"
    TNPSC_DAILY_PLAN_ENABLED = True
    TNPSC_DAILY_WORD_ENABLED = True
    TNPSC_DAILY_MOTIVATION_ENABLED = True
    TNPSC_DAILY_NOTIFICATION_TIME = "08:00"
    TNPSC_AI_PROVIDER = "openrouter"
    TNPSC_AI_MODEL = "openrouter/free"
    OPENROUTER_API_KEY = ""
    OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
    GEMINI_MODEL = "gemini-2.0-flash"
    OLLAMA_BASE_URL = "http://ollama:11434/v1"
    OLLAMA_MODEL = "llama3.2:3b"
    TNPSC_AI_TIMEOUT_SECONDS = 60
    GEMINI_API_KEY = ""
    TNPSC_AI_FALLBACK_PROVIDER = "gemini"
    TNPSC_AI_CONCURRENCY = 3
    TNPSC_EXTRACTION_WORKERS = 4
    TNPSC_SOURCE_CHANNEL_ID = 0
    TNPSC_SOURCE_CHANNEL_ENABLED = False
    TNPSC_SOURCE_CHANNEL_AUTO_PROCESS = True
    TNPSC_PYQ_DEFAULT_EXAM = "TNPSC Group 4"
    TNPSC_IMPORTANCE_MIN_PYQS = 1
    TNPSC_YOUTUBE_ENABLED = True
    TNPSC_YOUTUBE_MAX_DURATION = 7200
    YOUTUBE_COOKIES_FILE = ""
    MEGA_EMAIL = ""
    MEGA_PASSWORD = ""
    TERABOX_COOKIE = ""
    FICHIER_API_KEY = ""
    TNPSC_GDRIVE_ENABLED = True
    TNPSC_AUTO_SCOUT_ENABLED = True
    TNPSC_SCOUT_REQUIRE_APPROVAL = True
    AS_DOCUMENT = False
    AUTHORIZED_CHATS = ""
    AUTO_THUMBNAIL = False
    AUTO_THUMBNAIL_QUALITY = 95
    THUMBNAIL_MODE = "automatic"
    AUTORENAME_CLEAN_SEPARATORS = False
    MYANIMELIST_CLIENT_ID = ""
    MYANIMELIST_CLIENT_NAME = ""
    AUTORENAME = True
    BASE_URL = getenv("BASE_URL", "")
    BASE_URL_PORT = 8080
    BOT_TOKEN = ""
    HELPER_TOKENS = ""
    HELPER_STRINGS = ""
    HELPER_BOT_PROXIES = ""
    HELPER_USER_PROXIES = ""
    BOT_MAX_TASKS = 0
    BOT_PM = False
    CMD_SUFFIX = ""
    COLORED_BTNS = True
    DEFAULT_LANG = "en"
    DATABASE_URL = ""
    DEFAULT_UPLOAD = "rc"
    DELETE_LINKS = False
    DEBRID_LINK_API = ""
    DISABLE_TORRENTS = False
    DISABLE_LEECH = False
    DISABLE_BULK = False
    DISABLE_MULTI = False
    DISABLE_SEED = False
    DISABLE_FF_MODE = False
    DISABLE_JD = True
    DISABLE_NZB = True
    DISABLE_RSS = False
    DISABLE_SEARCH = False
    DISABLE_YTDLP = False
    MX_PLAYER_API_BASE = "internal"
    SITE_QUALITY_SELECTOR_TIMEOUT = 120
    MX_DEFAULT_AUDIO = "ask"
    AUTO_POSTER_ENABLED = False
    AUTO_POSTER_USE_AS_THUMBNAIL = True
    POST_TEMPLATE_ID = 1
    POST_BRAND_NAME = "Anime Starfall"
    POST_LOGO = ""
    SITES_LINKS = ""
    POST_MOVIE_CAPTION = (
        "<b>「 {title} - {year} 」</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "╔════◇═══════════◇════\n"
        "║ Season ➤ {season} ( {episodes} Episodes )\n"
        "║ IMBD ➤ {rating} Rating \n"
        "║ Genres ➤ {genres} \n"
        "║ Quality ➤ {resolution} {bit} {codec}\n"
        "║ Audio ➤ {languages} {audio_codec} {audio_channels} ~ {shortsub} \n"
        "╚════◇═══════════◇════\n\n"
        "<blockquote expandable>Synopsis :\n"
        "   {plot}</blockquote>"
    )
    POST_ANIME_CAPTION = (
        "<b>{title}</b>\n\n"
        "Quality: <code>{quality} {resolution} {bit} {codec}</code>\n"
        "Audio: <code>{audio}</code>\n"
        "Subtitles: <code>{subtitles}</code>\n\n"
        "<blockquote expandable>{synopsis}</blockquote>"
    )
    POST_TV_CAPTION = (
        "<b>{title}</b> S{season}E{episode}\n\n"
        "Quality: <code>{quality} {resolution} {bit} {codec}</code>\n"
        "Audio: <code>{audio}</code>\n"
        "Subtitles: <code>{subtitles}</code>\n\n"
        "<blockquote expandable>{plot}</blockquote>"
    )
    EQUAL_SPLITS = False
    EXCLUDED_EXTENSIONS = ""
    FFMPEG_CMDS = {
        "t": [
            "-threads 0 -i mltb.video -map 0:v:0? -map 0:a? -map 0:s? -c copy -max_muxing_queue_size 9999 mltb.mkv -del"
        ]
    }
    PERFORMANCE_PROFILE = "auto"
    FFMPEG_THREADS = 0
    FFMPEG_CPU_CORES = ""
    TG_COPY_DELAY = 0.15
    TG_FLOOD_WAIT_MULTIPLIER = 1.1
    MAX_PARALLEL_TASKS = 0
    SAFE_CPU_PERCENT = 88
    SAFE_FREE_RAM_MB = 768
    ARIA2_MAX_CONNECTION_PER_SERVER = 16
    ARIA2_SPLIT = 16
    ARIA2_MIN_SPLIT_SIZE = "1M"
    ARIA2_MAX_CONCURRENT_DOWNLOADS = 4
    ARIA2_MAX_OVERALL_DOWNLOAD_LIMIT = "0"
    ARIA2_MAX_OVERALL_UPLOAD_LIMIT = "1M"
    # Rust Engines (Varno downloader + rqbit BitTorrent + Auragram MTProto uploader)
    USE_VARNO = True
    VARNO_BIN = "varno"
    VARNO_RPC_SECRET = ""
    USE_RQBIT = True
    RQBIT_BIN = "rqbit"
    RQBIT_API_ADDR = "127.0.0.1:8090"
    RQBIT_LISTEN_PORT = 15026
    RQBIT_PERSISTENCE_DIR = "configs/rqbit"
    USE_AURAGRAM = True
    AURAGRAM_BIN = "auragram-uploader"
    AURAGRAM_LISTEN = "127.0.0.1:6810"
    AURAGRAM_RPC_SECRET = ""
    AURAGRAM_SESSION_DIR = "configs/auragram"
    AURAGRAM_WORKERS = 4
    QBIT_UPLOAD_LIMIT = 1048576
    BOT_THEME = "starfall"
    STATUS_THEME = "starfall"
    LIBRE_TRANSLATE_API_URL = ""
    LIBRE_TRANSLATE_API_KEY = ""
    SUBTITLE_TRANSLATE_PROVIDER = "libre"
    VIDEO_TOOLS_REPLY_TIMEOUT = 30
    VIDEO_TOOLS_LOGS = True
    AUTO_PROCESS_MESSAGE_MODE = "quiet"
    AUTO_PROCESS_LOGS = False
    AUTO_VT = False
    AUTO_ORDER = False
    AUTO_AUDIO_ORDER = ""
    AUTO_SUBTITLE_ORDER = ""
    FFMPEG_QUEUE_ENABLED = True
    FFMPEG_QUEUE_LOGS = True
    BATCH_TASK_RESTART_RESUME = True
    BLEECH_MAX_ACTIVE_DOWNLOADS = 1
    BLEECH_MAX_ACTIVE_UPLOADS = 2
    BLEECH_LINK_SIZE_LIMIT_GB = 0
    AUTO_PROCESS = False
    AUTO_LEECH = False
    AUTO_UNZIP = False
    AUTO_EXTRACT_STREAMS = False
    AUTO_EXTRACT_AUDIO_LANGS = ""
    AUTO_EXTRACT_SAVE_VPS = True
    AUTO_EXTRACT_UPLOAD_TG = False
    AUTO_REMOVE_STREAMS = False
    AUTO_KEEP_AUDIO_LANGS = ""
    AUTO_KEEP_SUBTITLE_LANGS = ""
    AUTO_MERGE = False
    AUTO_MERGE_SAFETY_MB = 150
    AUTO_INTRO_SUBTITLE = False
    AUTO_METADATA = True
    AUTO_RENAME = True
    INTRO_SUBTITLE_DURATION = 10
    INTRO_SUBTITLE_RANGES = "00:00:00 - 00:00:05 (5s) | 00:01:20 - 00:01:25 (5s) | 00:02:40 - 00:02:45 (5s) | 00:04:00 - 00:04:05 (5s) | 00:05:20 - 00:05:25 (5s) | 00:06:40 - 00:06:45 (5s) | 00:08:00 - 00:08:05 (5s) | 00:09:20 - 00:09:25 (5s) | 00:10:40 - 00:10:45 (5s) | 00:12:00 - 00:12:05 (5s) | 00:13:20 - 00:13:25 (5s) | 00:14:40 - 00:14:45 (5s) | 00:16:00 - 00:16:05 (5s) | 00:17:20 - 00:17:25 (5s) | 00:18:40 - 00:18:45 (5s)"
    INTRO_SUBTITLE_FADE_MS = 400
    INTRO_SUBTITLE_FONT = "Arial"
    INTRO_SUBTITLE_FONT_SIZE = 54
    INTRO_SUBTITLE_COLOR = "&H00FFFFFF"
    INTRO_SUBTITLE_OUTLINE_COLOR = "&H00FF9E2D"
    INTRO_SUBTITLE_COLOR_PALETTE = ""
    FILELION_API = ""
    MEDIA_STORE = True
    FORCE_SUB_IDS = ""
    GOFILE_API = ""
    GOFILE_FOLDER_ID = ""
    PIXELDRAIN_KEY = ""
    PROTECTED_API = ""
    BUZZHEAVIER_API = ""
    DEVUPLOADS_KEY = ""
    DEVUPLOADS_FOLDER = ""
    VIKINGFILE_HASH = ""
    VIKINGFILE_FOLDER = ""
    GDRIVE_ID = ""
    GD_DESP = "Uploaded with WZ Bot"
    AUTHOR_NAME = "StarfallX"
    AUTHOR_URL = "https://t.me/Anime_Starfall"
    INSTADL_API = ""
    IMDB_TEMPLATE = ""
    IMAGES = []
    IMG_SEARCH = ""
    IMG_PAGE = 1
    USE_IMAGES = False
    IMG_SOURCES = ["wallpaperflare"]
    INC_TASK_NOTIFY = False
    INC_TASK_RESUME = False
    INDEX_URL = ""
    IS_TEAM_DRIVE = False
    JD_EMAIL = ""
    JD_PASS = ""
    DIRECT_LIMIT = 0
    TORRENT_LIMIT = 0
    GD_DL_LIMIT = 0
    RC_DL_LIMIT = 0
    CLONE_LIMIT = 0
    JD_LIMIT = 0
    NZB_LIMIT = 0
    YTDLP_LIMIT = 0
    PLAYLIST_LIMIT = 0
    LEECH_LIMIT = 0
    # Permit large leeches and split them to Telegram-safe upload parts.
    # Set False only when LEECH_LIMIT should be enforced as a hard cap.
    ALLOW_LARGE_LEECH = True
    EXTRACT_LIMIT = 0
    ARCHIVE_LIMIT = 0
    STORAGE_LIMIT = 0
    LEECH_DUMP_CHAT = ""
    MISSAV_DUMP_CHAT = "-1003969712219"
    MISSAV_BACKUP_CHANNEL = "-1003969712219"
    MISSAV_TAGS_GROUP = "-1004486729792"
    MISSAV_ACTRESS_GROUP = "-1003967556547"
    MISSAV_CODES_GROUP = "-1004345896581"
    MISSAV_TOPIC_GROUP = "-1004326682090"
    MISSAV_SUBTITLE_GENERATION = False
    MISSAV_TRANSLATION = False
    MISSAV_DOWNLOAD_PROXY = ""
    WHISPER_MODEL = "medium"
    LINKS_LOG_ID = ""
    MIRROR_LOG_ID = ""
    CLEAN_LOG_MSG = False
    INCOMPLETE_TASK_NOTIFIER = False
    CTORRENT_AUTO_ADD_QBIT = False
    CTORRENT_KEEP_SOURCE = True
    CTORRENT_OUTPUT_DIR = "/usr/src/app/torrents/output"
    CTORRENT_PRIVATE = False
    CTORRENT_PIECE_LENGTH = 23
    CTORRENT_STORAGE_DIR = "/usr/src/app/torrents/seeding"
    CTORRENT_TRACKERS = "udp://tracker.opentrackr.org:1337/announce\nudp://open.stealth.si:80/announce\nudp://tracker.torrent.eu.org:451/announce\nudp://open.demonii.com:1337/announce"
    CTORRENT_BBCODE_TEMPLATE = "anime_release"
    CTORRENT_BBCODE_TEMPLATE_PATH = ""
    HAPPYFAPPY_URL = "https://www.happyfappy.net"
    HAPPYFAPPY_ANNOUNCE_URL = "https://tracker.happyfappy.net:2053/3at4w4xvnh6n651507c0vrnx14yu5hmn/announce"
    HAPPYFAPPY_USERNAME = ""
    HAPPYFAPPY_PASSWORD = ""
    HAPPYFAPPY_COOKIE = ""
    HAPPYFAPPY_COOKIE_FILE = "/usr/src/app/secrets/happyfappy.cookies.txt"
    HAPPYFAPPY_CATEGORY = "1"
    HAPPYFAPPY_TAGS = ""
    HAPPYFAPPY_IMAGE_HOST = "pixhost"
    HAPPYFAPPY_ANONYMOUS = False
    HAPPYFAPPY_AUTO_UPLOAD = False
    HAPPYFAPPY_SKIP_DUPE = True
    HAPPYFAPPY_DELETE_SOURCE_ON_FAILURE = False
    HAPPYFAPPY_PACK_MIN_SIZE_GB = 30.0
    HAPPYFAPPY_SEEDING_CHANNEL = ""
    HAPPYFAPPY_PACK_MAX_PREVIEW_SHEETS = 15
    KUFIRC_URL = "https://kufirc.com"
    KUFIRC_ANNOUNCE_URL = "http://kufirc.com:7456/pcscvrlpzrlko1pgjnunto103sg0abn6/announce"
    KUFIRC_COOKIE_FILE = "/usr/src/app/secrets/kufirc_cookies.txt"
    KUFIRC_CATEGORY = "13"
    KUFIRC_TAGS = ""
    KUFIRC_IMAGE_HOST = "luminapix"
    KUFIRC_ANONYMOUS = False
    KUFIRC_AUTO_UPLOAD = False
    KUFIRC_SKIP_DUPE = True
    KUFIRC_DELETE_SOURCE_ON_FAILURE = False
    KUFIRC_PACK_MIN_SIZE_GB = 30.0
    KUFIRC_SEEDING_CHANNEL = ""
    KUFIRC_PACK_MAX_PREVIEW_SHEETS = 15
    BITPORN_URL = "https://bitporn.eu"
    BITPORN_ANNOUNCE_URL = "https://bitporn.eu/announce/21f0b107f9c57d8b4e080e8ffcb47199"
    BITPORN_COOKIE_FILE = "/usr/src/app/secrets/bitporn_cookies.txt"
    BITPORN_CATEGORY = "15"
    BITPORN_RESOLUTION = "13"
    BITPORN_ANONYMOUS = False
    LUMINAPIX_URL = "https://luminapix.eu"
    LUMINAPIX_API_KEY = "chv_3v0_c477470feba69a79b75b31ac33bd2456d5a4d29e0adc9713af2ed616af13eb6b_ab4a85a93de3f5658c3a24ef5037deea0655b772bfaf33780c84b0402a74506b"
    LUMINAPIX_COOKIE_FILE = "/usr/src/app/secrets/luminapix_cookies.txt"
    BQLEECH_BATCH_SIZE_GB = 30
    BQLEECH_MAX_ACTIVE_DOWNLOADS = 1
    BQLEECH_MAX_ACTIVE_UPLOADS = 3
    LEECH_COMPLETE_MSG = True
    SEQUENTIAL_LEECH = True
    LEECH_PREFIX = ""
    LEECH_CAPTION = ""
    LEECH_SUFFIX = ""
    LEECH_FILENAME_REMNAME_AUTO = "🄰🅂-[S{season}E{episode}] {name} {year} {resolution} {bit} {ott} {quality} {codec} [{languages}-{audio_codec} {audio_channels}] {shortsub} ~ [@Anime_Starfall🥰]"
    LEECH_FILENAME_REMNAME_REGEX = r"www\.1TamilMV\.[^\s]+"
    LEECH_FONT = ""
    LEECH_SPLIT_SIZE = 2097152000
    MEDIA_GROUP = False
    HYBRID_LEECH = True
    USE_HYPER = True
    HYPER_THREADS = 0
    HYPER_PIPELINE = 4
    HYPER_CHUNK = 512 * 1024
    CPU_LIMIT = 20
    THROTTLE_SERVICES = "auto"
    HYDRA_IP = ""
    HYDRA_API_KEY = ""
    NAME_SWAP = ""
    OWNER_ID = 0
    QUEUE_ALL = 0
    QUEUE_DOWNLOAD = 2
    QUEUE_UPLOAD = 1
    QUEUE_BYPASS_SIZE_GB = 0
    RCLONE_FLAGS = ""
    RCLONE_PATH = ""
    RENAME_METHOD = "auto"
    RCLONE_SERVE_URL = ""
    SHOW_CLOUD_LINK = True
    RCLONE_SERVE_USER = ""
    RCLONE_SERVE_PASS = ""
    RCLONE_SERVE_PORT = 8081
    RSS_CHAT = ""
    RSS_DELAY = 600
    RSS_PARALLEL_DOWNLOADS = 8
    RSS_PARALLEL_UPLOADS = 2
    RSS_SIZE_LIMIT = 0
    TMV_AUTO_LEECH = False
    TMV_CATEGORY = "tamil"
    TMV_DUMP_CHAT = ""
    TMV_SEEN_ITEMS = ""
    TMV_SITE = ""
    FOURKHDHUB_AUTO_LEECH = False
    FOURKHDHUB_HOLLYWOOD_CHANNEL_ID = 0
    FOURKHDHUB_WEBSERIES_CHANNEL_ID = 0
    FOURKHDHUB_CHECK_INTERVAL_HOURS = 24
    FOURKHDHUB_USER_ID = 8814651149
    FOURKHDHUB_SEEN_ITEMS = ""
    XDMOVIES_AUTO_LEECH = False
    XDMOVIES_MOVIES_CHANNEL_ID = 0
    XDMOVIES_WEBSERIES_CHANNEL_ID = 0
    XDMOVIES_CHECK_INTERVAL_HOURS = 24
    XDMOVIES_USER_ID = 8814651149
    XDMOVIES_SEEN_ITEMS = ""
    XDMOVIES_SITE_URL = "https://huh.xdmovies.wtf"
    HINDIANIME_AUTO_LEECH = False
    HINDIANIME_CHANNEL_ID = 0
    HINDIANIME_CHECK_INTERVAL_HOURS = 24
    HINDIANIME_USER_ID = 8814651149
    HINDIANIME_SOLVER_URL = "http://flaresolverr:8191/v1"
    HINDIANIME_SEEN_ITEMS = ""
    SEARCH_API_LINK = ""
    SEARCH_LIMIT = 0
    SEARCH_PLUGINS = []
    SET_COMMANDS = True
    STATUS_LIMIT = 10
    STATUS_UPDATE_INTERVAL = 15
    STOP_DUPLICATE = False
    SUBTITLE_TRANSLATE_TARGET = "en"
    STREAMWISH_API = ""
    SUDO_USERS = ""
    TELEGRAM_API = 0
    TELEGRAM_HASH = ""
    TG_PROXY = None
    TMDB_ACCESS_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiI1MDhlNzY2NWY3ZDQ4ZjRjY2E4NWY0ZjRlOWE1MDc1MiIsIm5iZiI6MTc3OTYwMDYzNS42ODMsInN1YiI6IjZhMTI4Y2ZiNTAyNTY4YzAzMmE5Yzc2OSIsInNjb3BlcyI6WyJhcGlfcmVhZCJdLCJ2ZXJzaW9uIjoxfQ.yfpe43l1vXyjOpbs2szrHIPW4JCffLB5Aw18l-QJems"
    THUMBNAIL_LAYOUT = ""
    INTRO_SUBTITLE_TEXT = "[@Anime_Starfall🥰]"
    VERIFY_TIMEOUT = 0
    LOGIN_PASS = ""
    TORRENT_TIMEOUT = 0
    TIMEZONE = "Asia/Kolkata"
    USER_MAX_TASKS = 0
    USER_TIME_INTERVAL = 0
    UPLOAD_PATHS = {}
    UPLOAD_ENGINE = "StarFallX"
    UPLOAD_ENGINE_VERSION = "1.2"
    USER_BOT_TOKEN_UPLOAD = True
    USER_BOT_TOKEN_MAX_ACTIVE = 1
    HELPER_TOKEN_PIN_REQUIRED = True
    HELPER_TOKEN_BACKUP_LIMIT = 5
    HELPER_TOKEN_OWNER_CAN_USE_APPROVED = True
    HELPER_TOKEN_NORMAL_USERS_GLOBAL_FALLBACK = True
    GLOBAL_UPLOAD_BOT_TOKENS = ""
    GLOBAL_UPLOAD_BOT_ENABLED = True
    GLOBAL_UPLOAD_BOT_MAX_ACTIVE = 1
    MAIN_BOT_FALLBACK_UPLOADS = 1
    PREMIUM_UPLOAD_WORKERS = 2
    UPLOAD_QUEUE_ENABLED = True
    UPLOAD_MAX_ACTIVE_TOTAL = 0
    UPLOAD_SAFE_CPU_GUARD = True
    UPLOAD_BOT_TOKEN_BLACKLIST = ""
    UPLOAD_BOT_COOLDOWN_SECONDS = 300
    UPLOAD_PRIVATE_DUMP_ONLY_KEYWORDS = ""
    UPLOAD_PRIVATE_DUMP_ONLY_DOMAINS = ""
    OWNER_SESSION_STRINGS = ""
    OWNER_HELPER_BOT_TOKENS = ""
    DRIVE_CATEGORY_MODE = False
    DRIVE_CATEGORY_SA = ""
    UPDATE_PKGS = True
    UPSTREAM_REPO = "https://github.com/mari8438/WZML-X"
    UPSTREAM_BRANCH = "starfallx-v1.2-video-tools"
    USENET_SERVERS = []
    USER_SESSION_STRING = ""
    USER_TRANSMISSION = True
    TRANSMISSION_MODE = "both"
    USE_SERVICE_ACCOUNTS = False
    WEB_ACCESS_PASSWORD = ""
    WEB_PINCODE = True
    YT_DLP_OPTIONS = {}
    YT_DESP = "Uploaded with StarfallX bot"
    YT_TAGS = ["telegram", "bot", "youtube"]
    YT_CATEGORY_ID = 22
    YT_PRIVACY_STATUS = "unlisted"

    @classmethod
    def get(cls, key):
        return getattr(cls, key) if hasattr(cls, key) else None

    @classmethod
    def set(cls, key, value):
        if hasattr(cls, key):
            value = cls._convert_env_type(key, value)
            setattr(cls, key, value)
        else:
            raise KeyError(f"{key} is not a valid configuration key.")

    @classmethod
    def get_all(cls):
        return {
            key: getattr(cls, key)
            for key in cls.__dict__.keys()
            if not key.startswith("__") and not callable(getattr(cls, key))
        }

    @classmethod
    def load(cls):
        cls.load_config()
        cls.load_env()

    @classmethod
    def load_config(cls):
        try:
            settings = import_module("config")
        except ModuleNotFoundError:
            return
        for attr in dir(settings):
            if hasattr(cls, attr):
                value = getattr(settings, attr)
                if not value:
                    continue
                if isinstance(value, str):
                    value = value.strip()
                if attr == "DEFAULT_UPLOAD" and value != "gd":
                    value = "rc"
                elif attr in [
                    "BASE_URL",
                    "RCLONE_SERVE_URL",
                    "INDEX_URL",
                    "SEARCH_API_LINK",
                ]:
                    if value:
                        value = value.strip("/")
                elif attr == "USENET_SERVERS":
                    try:
                        if not value[0].get("host"):
                            continue
                    except Exception:
                        continue
                setattr(cls, attr, value)
        for key in ["BOT_TOKEN", "OWNER_ID", "TELEGRAM_API", "TELEGRAM_HASH"]:
            value = getattr(cls, key)
            if isinstance(value, str):
                value = value.strip()
            if not value:
                raise ValueError(f"{key} variable is missing!")

    @classmethod
    def load_env(cls):
        config_vars = cls.get_all()
        for key in config_vars:
            env_value = getenv(key)
            if env_value is not None:
                converted_value = cls._convert_env_type(key, env_value)
                cls.set(key, converted_value)

    @classmethod
    def _convert_env_type(cls, key, value):
        original_value = getattr(cls, key, None)
        if original_value is None:
            return value
        elif isinstance(original_value, bool):
            if isinstance(value, bool):
                return value
            return str(value).lower() in ("true", "1", "yes")
        elif isinstance(original_value, int):
            if isinstance(value, int):
                return value
            try:
                return int(value)
            except (ValueError, TypeError):
                return original_value
        elif isinstance(original_value, float):
            if isinstance(value, float):
                return value
            try:
                return float(value)
            except (ValueError, TypeError):
                return original_value
        elif isinstance(original_value, list):
            if isinstance(value, list):
                return value
            if isinstance(value, str):
                try:
                    parsed = literal_eval(value)
                    if isinstance(parsed, list):
                        return parsed
                except (ValueError, SyntaxError):
                    pass
                if value.startswith("[") and value.endswith("]"):
                    return original_value
                return [v.strip() for v in value.split(",") if v.strip()]
            return original_value
        elif isinstance(original_value, dict):
            if isinstance(value, dict):
                return value
            if isinstance(value, str):
                try:
                    parsed = literal_eval(value)
                    if isinstance(parsed, dict):
                        return parsed
                except (ValueError, SyntaxError):
                    pass
            return original_value
        return value

    @classmethod
    def load_dict(cls, config_dict):
        aliases = {
            "HDHUB_HOLLYWOOD_CHANNEL_ID": "FOURKHDHUB_HOLLYWOOD_CHANNEL_ID",
            "HDHUB_WEBSERIES_CHANNEL_ID": "FOURKHDHUB_WEBSERIES_CHANNEL_ID",
            "FOURKHD_HOLLYWOOD_CHANNEL_ID": "FOURKHDHUB_HOLLYWOOD_CHANNEL_ID",
            "FOURKHD_WEBSERIES_CHANNEL_ID": "FOURKHDHUB_WEBSERIES_CHANNEL_ID",
            "ANIME_CHANNEL_ID": "HINDIANIME_CHANNEL_ID",
            "HAZ_CHANNEL_ID": "HINDIANIME_CHANNEL_ID",
            "XDM_MOVIES_CHANNEL_ID": "XDMOVIES_MOVIES_CHANNEL_ID",
            "XDM_WEBSERIES_CHANNEL_ID": "XDMOVIES_WEBSERIES_CHANNEL_ID",
            "PROJECT1_MOVIES_TARGET": "XDMOVIES_MOVIES_CHANNEL_ID",
            "PROJECT1_SERIES_TARGET": "XDMOVIES_WEBSERIES_CHANNEL_ID",
            "XDMOVIES_HOLLYWOOD_CHANNEL_ID": "XDMOVIES_MOVIES_CHANNEL_ID",
        }
        for alias_key, target_key in aliases.items():
            if alias_key in config_dict and target_key not in config_dict:
                config_dict[target_key] = config_dict[alias_key]

        for key, value in config_dict.items():
            if hasattr(cls, key):
                if key == "DEFAULT_UPLOAD" and value != "gd":
                    value = "rc"
                elif key in [
                    "BASE_URL",
                    "RCLONE_SERVE_URL",
                    "INDEX_URL",
                    "SEARCH_API_LINK",
                ]:
                    if value:
                        value = value.strip("/")
                elif key == "USENET_SERVERS":
                    try:
                        if not value[0].get("host"):
                            value = []
                    except Exception:
                        value = []
                value = cls._convert_env_type(key, value)
                setattr(cls, key, value)
        for key in ["BOT_TOKEN", "OWNER_ID", "TELEGRAM_API", "TELEGRAM_HASH"]:
            value = getattr(cls, key)
            if isinstance(value, str):
                value = value.strip()
            if not value:
                raise ValueError(f"{key} variable is missing!")


class BinConfig:
    ARIA2_NAME = bin_name(0)
    QBIT_NAME = bin_name(1)
    FFMPEG_NAME = bin_name(2)
    RCLONE_NAME = bin_name(3)
    SABNZBD_NAME = bin_name(4)
    MKVMERGE_NAME = bin_name(5)
