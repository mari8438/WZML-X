from asyncio import Lock, create_task, sleep
from html import escape, unescape
from logging import getLogger
from os import path as ospath, walk
from re import IGNORECASE, match as re_match, sub as re_sub
from time import time

from aioshutil import rmtree
from natsort import natsorted
from PIL import Image
from pyrogram.errors import BadRequest, FloodWait, RPCError

try:
    from pyrogram.errors import FloodPremiumWait
except ImportError:
    FloodPremiumWait = FloodWait
from aiofiles.os import (
    path as aiopath,
    remove,
    rename,
)
from pyrogram.types import (
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
)
from tenacity import (
    RetryError,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from ....core.config_manager import Config
from ....core.tg_client import TgClient
from ...ext_utils.bot_utils import sync_to_async
from ...ext_utils.files_utils import get_base_name, is_archive
from ...ext_utils.performance import (
    get_premium_upload_workers,
    get_tg_copy_delay,
    get_tg_flood_wait_multiplier,
)
from ...ext_utils.starfallx_upload import (
    UploadRoute,
    parse_dump_chat,
    private_dump_only,
    starfallx_upload,
)
from .auragram_client import AuragramClient
from ...ext_utils.status_utils import get_readable_file_size, get_readable_time
from ...telegram_helper.message_utils import send_message
from ...ext_utils.media_utils import (
    apply_caption_word_replace,
    apply_filename_word_replace,
    apply_regex_rename,
    apply_template_rename,
    build_caption_metadata,
    choose_media_title_seed,
    clean_autorename_separators,
    clean_rss_filename,
    download_image_thumb,
    ensure_hd_video_thumb,
    get_anime_landscape_thumbnail,
    get_audio_thumbnail,
    get_document_type,
    get_final_poster_url,
    get_landscape_provider_thumbnail_url,
    get_telegram_document_thumb,
    get_media_info,
    get_multiple_frames_thumbnail,
    get_video_dimensions,
    get_video_thumbnail,
)
from ...telegram_helper.message_utils import delete_message

LOGGER = getLogger(__name__)

PERMANENT_DESTINATION_ERRORS = {
    "CHANNEL_INVALID",
    "CHAT_ADMIN_REQUIRED",
    "PEER_ID_INVALID",
    "USER_NOT_PARTICIPANT",
}


def _retry_direct_upload(error):
    error_text = f"{type(error).__name__}: {error}".upper()
    return not any(code in error_text for code in PERMANENT_DESTINATION_ERRORS)


def _to_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    return text in {"1", "true", "yes", "y", "on"} if text else default


def _is_permanent_thumb(path):
    if not path or str(path).strip().lower() == "none":
        return False
    try:
        abs_p = ospath.abspath(path)
        return abs_p.startswith(ospath.abspath("thumbnails"))
    except Exception:
        return False


_CHANNEL_COPY_LOCKS: dict[str, Lock] = {}


class TelegramUploader:
    def __init__(self, listener, path):
        self._last_uploaded = 0
        self._processed_bytes = 0
        self._listener = listener
        self._path = path
        self._client = None
        self._start_time = time()
        self._transfer_start_time = None
        self._last_speed_update = 0.0
        self._bytes_in_window = 0
        self._current_speed = 0.0
        self._total_files = 0
        self._thumb = self._listener.thumb
        self._msgs_dict = {}
        self._corrupted = 0
        self._is_corrupted = False
        self._media_dict = {"videos": {}, "documents": {}}
        self._last_msg_in_group = False
        self._up_path = ""
        self._lprefix = ""
        self._lsuffix = ""
        self._lcaption = ""
        self._caption_word_replace = ""
        self._lfont = ""
        self._complete_msg = True
        self._sequential_leech = True
        self._bot_pm = False
        self._media_group = False
        self._is_private = False
        self._sent_msg = None
        self._log_msg = None
        self._user_session = self._listener.user_transmission
        self._error = ""
        self._deferred_copies = []
        self._active_route = None
        self._private_dump_only = False
        self._private_dump_warned = False
        self._premium_workers = (
            get_premium_upload_workers() if self._user_session else 1
        )

    async def _upload_progress(self, current, _):
        if self._listener.is_cancelled:
            if self._active_route and self._active_route.direct:
                self._active_route.client.stop_transmission()
            elif self._user_session:
                TgClient.user.stop_transmission()
            else:
                self._listener.client.stop_transmission()
        now = time()
        if self._transfer_start_time is None:
            self._transfer_start_time = now
            self._last_speed_update = now
            self._bytes_in_window = 0
            self._current_speed = 0.0

        chunk_size = current - self._last_uploaded
        self._last_uploaded = current
        self._processed_bytes += chunk_size
        self._bytes_in_window += chunk_size

        elapsed = now - getattr(self, "_last_speed_update", now)
        if elapsed >= 1.0:
            self._current_speed = self._bytes_in_window / elapsed
            self._bytes_in_window = 0
            self._last_speed_update = now

    async def _user_settings(self):
        settings_map = {
            "MEDIA_GROUP": ("_media_group", False),
            "BOT_PM": ("_bot_pm", False),
            "LEECH_PREFIX": ("_lprefix", ""),
            "LEECH_SUFFIX": ("_lsuffix", ""),
            "LEECH_CAPTION": ("_lcaption", ""),
            "CAPTION_WORD_REPLACE": ("_caption_word_replace", ""),
            "LEECH_FONT": ("_lfont", ""),
            "LEECH_COMPLETE_MSG": ("_complete_msg", True),
            "SEQUENTIAL_LEECH": ("_sequential_leech", True),
        }

        for key, (attr, default) in settings_map.items():
            setattr(
                self,
                attr,
                self._listener.user_dict.get(key) or getattr(Config, key, default),
            )

        if hasattr(self._listener, "is_season_pack"):
            is_pack = bool(getattr(self._listener, "is_season_pack", False))
            if is_pack:
                self._listener.force_anime_thumbnail = False
            elif getattr(self._listener, "rss_auto_leech", False):
                self._listener.force_anime_thumbnail = True

        if self._thumb != "none" and not await aiopath.exists(self._thumb):
            self._thumb = None

    async def _msg_to_reply(self):
        if getattr(self._listener, "rss_auto_leech", False) and not self._listener.up_dest:
            self._sent_msg = self._listener.message
            return True
        if self._listener.up_dest:
            msg_link = ""
            try:
                if (
                    self._listener.is_super_chat
                    and self._listener.message
                    and getattr(self._listener.message, "chat", None) is not None
                ):
                    msg_link = self._listener.message.link or ""
            except Exception:
                msg_link = ""
            msg = f"""➲ <b><u>Leech Started :</u></b>
┃
┠ <b>User :</b> {self._listener.user.mention} ( #ID{self._listener.user_id} ){f"\n┠ <b>Message Link :</b> <a href='{msg_link}'>Click Here</a>" if msg_link else ""}
┖ <b>Source :</b> <a href='{self._listener.source_url}'>Click Here</a>"""
            try:
                await TgClient.bot.resolve_peer(self._listener.up_dest)
                self._log_msg = await TgClient.bot.send_message(
                    chat_id=self._listener.up_dest,
                    text=msg,
                    disable_web_page_preview=True,
                    message_thread_id=self._listener.chat_thread_id,
                    disable_notification=True,
                )
                self._sent_msg = self._log_msg
                if self._user_session:
                    try:
                        user_msg = await TgClient.user.get_messages(
                            chat_id=self._sent_msg.chat.id,
                            message_ids=self._sent_msg.id,
                        )
                        if user_msg is not None:
                            self._sent_msg = user_msg
                    except Exception:
                        pass
                if hasattr(self._sent_msg, "chat") and self._sent_msg.chat:
                    self._is_private = self._sent_msg.chat.type.name == "PRIVATE"
                leech_dest, thread_id = self._get_leech_dest()
                if (
                    leech_dest
                    and str(leech_dest) != str(self._listener.up_dest)
                    and not self._sequential_leech
                ):
                    try:
                        copy_kwargs = {"chat_id": leech_dest}
                        if thread_id is not None:
                            copy_kwargs["message_thread_id"] = thread_id
                        await self._log_msg.copy(**copy_kwargs)
                    except Exception as e:
                        if not self._listener.is_cancelled:
                            LOGGER.error(
                                f"Failed to copy 'Leech Started' message to {self._listener.leech_dest}: {e}"
                            )
                            await send_message(
                                self._listener.user_id,
                                f"Failed to send 'Leech Started' message to {self._listener.leech_dest}\n{e}",
                            )
            except Exception as e:
                error_name = type(e).__name__
                if error_name in {
                    "ChannelInvalid",
                    "ChatAdminRequired",
                    "PeerIdInvalid",
                    "UserNotParticipant",
                }:
                    error = (
                        "Upload destination is inaccessible. Add the upload bot "
                        "to the destination, grant permission to post, and verify "
                        "the chat/topic ID."
                    )
                else:
                    error = f"Unable to use upload destination: {e}"
                await self._listener.on_upload_error(error)
                return False

        elif self._user_session:
            self._sent_msg = await TgClient.user.get_messages(
                chat_id=self._listener.message.chat.id, message_ids=self._listener.mid
            )
            if self._sent_msg is None:
                self._sent_msg = await TgClient.user.send_message(
                    chat_id=self._listener.message.chat.id,
                    text="Deleted Cmd Message! Don't delete the cmd message again!",
                    disable_web_page_preview=True,
                    disable_notification=True,
                )
        else:
            self._sent_msg = self._listener.message
        return True

    async def _prepare_file(self, pre_file_, dirpath):
        cap_file_ = file_ = pre_file_
        source_path = self._up_path or ospath.join(dirpath, pre_file_)
        template_data = await build_caption_metadata(
            pre_file_,
            source_path,
            source_filename=pre_file_,
            file_caption=getattr(self._listener, "file_details", {}).get("caption", ""),
            first_file=getattr(self._listener, "file_details", {}).get("first_file", ""),
            custom_name=getattr(self._listener, "custom_name", ""),
            link=getattr(self._listener, "source_url", ""),
            merge_source_name=getattr(self._listener, "merge_source_name", ""),
            prefer_filename=True,
            include_md5="md5" in str(self._lcaption or "").lower(),
        )
        rss_rename_mode = getattr(self._listener, "rss_rename_mode", "")
        if getattr(self._listener, "rss_auto_leech", False) and rss_rename_mode in (
            "title",
            "remove_dots",
        ):
            rss_title = str(getattr(self._listener, "rss_item_title", "") or "").strip()
            if rss_title:
                _, rss_ext = ospath.splitext(rss_title)
                _, file_ext = ospath.splitext(pre_file_)
                file_ = rss_title if rss_ext else f"{rss_title}{file_ext}"
                if rss_rename_mode == "remove_dots":
                    file_ = clean_rss_filename(file_)
                cap_file_ = file_
                self._listener.skip_auto_rename = True
                rss_skip_prefix_suffix = True
            else:
                rss_skip_prefix_suffix = False
        else:
            rss_skip_prefix_suffix = False
        # AutoRename logic: apply before prefix/suffix
        autorename_enabled = (
            self._listener.user_dict.get("AUTORENAME")
            if "AUTORENAME" in self._listener.user_dict
            else Config.AUTORENAME
        )
        rename_method = (
            self._listener.user_dict.get("RENAME_METHOD")
            or Config.RENAME_METHOD
        )

        auto_process_enabled = (
            self._listener.user_dict.get("AUTO_PROCESS")
            if "AUTO_PROCESS" in self._listener.user_dict
            else getattr(Config, "AUTO_PROCESS", False)
        )
        if auto_process_enabled:
            autorename_enabled = bool(autorename_enabled)
        has_custom_auto = bool(
            self._listener.user_dict.get("lremname_auto")
            or Config.LEECH_FILENAME_REMNAME_AUTO
        )
        if getattr(self._listener, "skip_auto_rename", False):
            if not has_custom_auto:
                autorename_enabled = False

        if autorename_enabled:
            try:
                if rename_method == "auto":
                    template = (
                        self._listener.user_dict.get("lremname_auto")
                        or Config.LEECH_FILENAME_REMNAME_AUTO
                    )
                    if template:
                        file_ = await apply_template_rename(
                            file_,
                            template,
                            self._up_path,
                            file_caption=getattr(self._listener, "file_details", {}).get("caption", ""),
                            first_file=getattr(self._listener, "file_details", {}).get("first_file", ""),
                            custom_name=getattr(self._listener, "custom_name", ""),
                            link=getattr(self._listener, "source_url", ""),
                            merge_source_name=getattr(self._listener, "merge_source_name", ""),
                            prefer_filename=True,
                            source_filename=pre_file_,
                            template_metadata=template_data,
                        )
                        cap_file_ = file_
                        clean_separators = self._listener.user_dict.get(
                            "AUTORENAME_CLEAN_SEPARATORS",
                            getattr(Config, "AUTORENAME_CLEAN_SEPARATORS", False),
                        )
                        if clean_separators:
                            file_ = clean_autorename_separators(file_)
                            cap_file_ = file_
                elif rename_method == "regex":
                    pattern = (
                        self._listener.user_dict.get("lremname_regex")
                        or Config.LEECH_FILENAME_REMNAME_REGEX
                    )
                    if pattern:
                        file_ = apply_regex_rename(file_, pattern)
                        cap_file_ = file_
            except Exception as e:
                LOGGER.warning(f"AutoRename failed for {pre_file_}: {e}")

        if (
            getattr(self._listener, "rss_auto_leech", False)
            and not rss_skip_prefix_suffix
            and rss_rename_mode == "remove_dots"
        ):
            file_ = clean_rss_filename(file_)
            cap_file_ = clean_rss_filename(cap_file_)

        if self._lprefix and not rss_skip_prefix_suffix:
            raw_prefix = re_sub(r"<.*?>", "", self._lprefix).replace(r"\s", " ").strip()
            clean_lprefix = self._lprefix.replace(r"\s", " ")
            if not cap_file_.startswith(raw_prefix) and not cap_file_.startswith("🄰🅂-"):
                cap_file_ = clean_lprefix + cap_file_
            self._lprefix = raw_prefix
            if not file_.startswith(raw_prefix) and not file_.startswith("🄰🅂-"):
                file_ = f"{clean_lprefix}{file_}"

        if self._lsuffix and not rss_skip_prefix_suffix:
            raw_suffix = re_sub(r"<.*?>", "", self._lsuffix).replace(r"\s", " ").strip()
            name, ext = ospath.splitext(cap_file_)
            if raw_suffix and raw_suffix not in name and "@Anime_Starfall" not in name:
                cap_file_ = name + self._lsuffix.replace(r"\s", " ") + ext
            self._lsuffix = raw_suffix

        cap_mono = (
            f"<{self._lfont}>{cap_file_}</{self._lfont}>"
            if self._lfont
            else cap_file_
        )
        if self._lcaption:
            caption_template = re_sub(
                r"(\\\||\\\{|\\\}|\\s)",
                lambda m: {r"\|": "%%", r"\{": "&%&", r"\}": "$%$", r"\s": " "}[
                    m.group(0)
                ],
                self._lcaption,
            )

            parts = caption_template.split("|")
            parts[0] = re_sub(
                r"\{([^}]+)\}", lambda m: f"{{{m.group(1).lower()}}}", parts[0]
            )
            up_path = source_path
            caption_data = await build_caption_metadata(
                cap_file_,
                up_path,
                mime_type=self._listener.file_details.get("mime_type", "text/plain"),
                upload_filename=file_,
                prefilename=self._listener.file_details.get("filename", ""),
                precaption=self._listener.file_details.get("caption", ""),
                file_caption=self._listener.file_details.get("caption", ""),
                first_file=self._listener.file_details.get("first_file", ""),
                custom_name=getattr(self._listener, "custom_name", ""),
                link=getattr(self._listener, "source_url", ""),
                source_filename=pre_file_,
                template_metadata=template_data,
                include_md5="md5" in str(self._lcaption or "").lower(),
            )
            try:
                cap_mono = parts[0].format_map(caption_data)
            except Exception as e:
                LOGGER.warning(f"Caption format failed for {pre_file_}: {e}")
                cap_mono = cap_file_

            for part in parts[1:]:
                args = part.split(":")
                cap_mono = cap_mono.replace(
                    args[0],
                    args[1] if len(args) > 1 else "",
                    int(args[2]) if len(args) == 3 else -1,
                )
            cap_mono = re_sub(
                r"%%|&%&|\$%\$",
                lambda m: {"%%": "|", "&%&": "{", "$%$": "}"}[m.group()],
                cap_mono,
            )
        if len(file_) > 255:
            if is_archive(file_):
                name = get_base_name(file_)
                ext = file_.split(name, 1)[1]
            elif match := re_match(r".+(?=\..+\.0*\d+$)|.+(?=\.part\d+\..+$)", file_):
                name = match.group(0)
                ext = file_.split(name, 1)[1]
            elif len(fsplit := ospath.splitext(file_)) > 1:
                name = fsplit[0]
                ext = fsplit[1]
            else:
                name = file_
                ext = ""
            if self._lsuffix:
                ext = f"{self._lsuffix}{ext}"
            name = name[: 255 - len(ext)]
            file_ = f"{name}{ext}"
        elif self._lsuffix:
            name, ext = ospath.splitext(file_)
            if self._lsuffix not in name and "@Anime_Starfall" not in name:
                file_ = f"{name}{self._lsuffix}{ext}"

        if self._caption_word_replace:
            try:
                file_ = apply_filename_word_replace(
                    file_, self._caption_word_replace
                )
            except ValueError as error:
                LOGGER.warning(f"Filename replacement skipped for {pre_file_}: {error}")
            cap_mono = apply_caption_word_replace(
                cap_mono, self._caption_word_replace
            )

        if pre_file_ != file_:
            new_path = ospath.join(dirpath, file_)
            await rename(self._up_path, new_path)
            self._up_path = new_path

        return cap_mono

    def _get_input_media(self, subkey, key):
        rlist = []
        for msg in self._media_dict[key][subkey]:
            if key == "videos":
                input_media = InputMediaVideo(
                    media=msg.video.file_id, caption=msg.caption
                )
            else:
                input_media = InputMediaDocument(
                    media=msg.document.file_id, caption=msg.caption
                )
            rlist.append(input_media)
        return rlist

    async def _send_screenshots(self, dirpath, outputs):
        inputs = [
            InputMediaPhoto(ospath.join(dirpath, p), p.rsplit("/", 1)[-1])
            for p in outputs
        ]
        for i in range(0, len(inputs), 10):
            batch = inputs[i : i + 10]
            if Config.BOT_PM:
                await TgClient.bot.send_media_group(
                    chat_id=self._listener.user_id,
                    media=batch,
                    disable_notification=True,
                )
            self._sent_msg = (
                await self._sent_msg.reply_media_group(
                    media=batch,
                    quote=True,
                    disable_notification=True,
                )
            )[-1]

    async def _send_auto_post(self):
        post = getattr(self._listener, "auto_post", None)
        if not post:
            return
        # Only suppress poster messages for automated RSS anime single-episode tasks when not explicitly enabled
        if (
            getattr(self._listener, "rss_auto_leech", False)
            and not getattr(self._listener, "is_season_pack", False)
            and not _to_bool(self._listener.user_dict.get("AUTO_POSTER_SEND_MESSAGE"), False)
        ):
            LOGGER.info("TelegramUploader: skipping poster details message for RSS single episode.")
            return
        send_post_msg = self._listener.user_dict.get(
            "AUTO_POSTER_SEND_MESSAGE",
            getattr(Config, "AUTO_POSTER_SEND_MESSAGE", True),
        )
        if not _to_bool(send_post_msg, True):
            return
        path = post.get("path")
        if not path or not await aiopath.exists(path):
            return
        try:
            caption = post.get("caption") or "<b>Poster</b>"
            target = self._sent_msg or self._listener.message
            poster_followup = caption if len(str(caption)) > 1000 else ""
            media_caption = (
                f"<b>{escape(str(post.get('title') or self._listener.name)[:900])}</b>"
                if poster_followup
                else caption
            )
            sent = await send_message(target, media_caption, photo=path)
            if sent and hasattr(sent, "chat") and getattr(sent, "chat", None):
                self._sent_msg = sent
                if poster_followup:
                    await self._send_caption_followup(sent, poster_followup)
                if (
                    (self._listener.is_super_chat or self._listener.up_dest)
                    and not self._is_private
                ):
                    self._queue_deferred_copy(sent)
        except Exception as err:
            LOGGER.warning(f"Failed to send auto poster: {err}", exc_info=True)

    async def _send_media_group(self, subkey, key, msgs):
        for index, msg in enumerate(msgs):
            if self._listener.hybrid_leech or not self._user_session:
                msgs[index] = await self._listener.client.get_messages(
                    chat_id=msg[0], message_ids=msg[1]
                )
            else:
                msgs[index] = await TgClient.user.get_messages(
                    chat_id=msg[0], message_ids=msg[1]
                )
        msgs_list = await msgs[0].reply_to_message.reply_media_group(
            media=self._get_input_media(subkey, key),
            quote=True,
            disable_notification=True,
        )
        for msg in msgs:
            if msg.link in self._msgs_dict:
                del self._msgs_dict[msg.link]
            await delete_message(msg)
        del self._media_dict[key][subkey]
        if self._listener.is_super_chat or self._listener.up_dest:
            for m in msgs_list:
                self._msgs_dict[m.link] = m.caption
                self._queue_deferred_copy(m)
        self._sent_msg = msgs_list[-1]


    def _queue_deferred_copy(self, msg):
        if not msg:
            return
        if self._private_dump_only:
            if not self._private_dump_warned:
                self._private_dump_warned = True
                create_task(
                    send_message(
                        self._listener.user_id,
                        "StarFallX: this task matched private-dump-only filters, so forwarding to user PM/dump was skipped.",
                    )
                )
            return
        if self._bot_pm or self._listener.leech_dest:
            if self._sequential_leech:
                self._deferred_copies.append((msg.chat.id, msg.id))
            else:
                create_task(self._copy_deferred_message(msg.chat.id, msg.id))

    def _get_leech_dest(self):
        leech_dest = self._listener.leech_dest
        thread_id = None
        if not leech_dest:
            return None, None
        if not isinstance(leech_dest, int):
            if "|" in str(leech_dest):
                leech_dest, thread_id = str(leech_dest).split("|", 1)
                thread_id = int(thread_id) if thread_id.lstrip("-").isdigit() else None
            if str(leech_dest).lstrip("-").isdigit():
                leech_dest = int(leech_dest)
        return leech_dest, thread_id

    async def _copy_message_with_backoff(self, **kwargs):
        try:
            return await TgClient.bot.copy_message(**kwargs)
        except (FloodWait, FloodPremiumWait) as f:
            wait_time = max(f.value + 1, f.value * get_tg_flood_wait_multiplier())
            LOGGER.warning(f"Copy flood wait: sleeping {wait_time:.1f}s")
            await sleep(wait_time)
            return await TgClient.bot.copy_message(**kwargs)
        except Exception as error:
            if isinstance(error, BadRequest) and "MEDIA_CAPTION_TOO_LONG" in str(error).upper():
                source = await TgClient.bot.get_messages(
                    chat_id=kwargs["from_chat_id"],
                    message_ids=kwargs["message_id"],
                )
                original_caption = getattr(source, "caption", None)
                clean_kwargs = dict(kwargs)
                clean_kwargs["caption"] = "<code>Uploaded file</code>"
                copied = await TgClient.bot.copy_message(**clean_kwargs)
                if original_caption:
                    await self._send_caption_followup(copied, original_caption)
                return copied
            try:
                LOGGER.warning(
                    f"copy_message failed ({error}), attempting forward_messages fallback"
                )
                msgs = await TgClient.bot.forward_messages(
                    chat_id=kwargs.get("chat_id"),
                    from_chat_id=kwargs.get("from_chat_id"),
                    message_ids=kwargs.get("message_id"),
                )
                return msgs[0] if isinstance(msgs, list) and msgs else msgs
            except Exception:
                raise error

    async def _flush_deferred_copies(self):
        if not self._deferred_copies:
            return
        leech_dest, _ = self._get_leech_dest()
        lock_key = str(leech_dest) if leech_dest else "default"
        if lock_key not in _CHANNEL_COPY_LOCKS:
            _CHANNEL_COPY_LOCKS[lock_key] = Lock()
        async with _CHANNEL_COPY_LOCKS[lock_key]:
            LOGGER.info(
                f"Flushing {len(self._deferred_copies)} deferred copies to destination ({lock_key}) sequentially..."
            )
            for chat_id, msg_id in self._deferred_copies:
                if self._listener.is_cancelled:
                    return
                await self._copy_deferred_message(chat_id, msg_id)
                await sleep(get_tg_copy_delay())

    async def _copy_deferred_message(self, chat_id, msg_id):
        leech_dest, thread_id = self._get_leech_dest()
        if self._bot_pm:
            try:
                await self._copy_message_with_backoff(
                    chat_id=self._listener.user_id,
                    from_chat_id=chat_id,
                    message_id=msg_id,
                    reply_to_message_id=(
                        self._listener.pm_msg.id
                        if self._listener.pm_msg
                        else None
                    ),
                )
            except Exception as err:
                LOGGER.error(f"Failed To Send in BotPM:\n{str(err)}")
        if leech_dest and str(leech_dest) != str(chat_id):
            try:
                copied = await self._copy_message_with_backoff(
                    chat_id=leech_dest,
                    from_chat_id=chat_id,
                    message_id=msg_id,
                    message_thread_id=thread_id,
                )
                if copied and hasattr(copied, "link") and copied.link:
                    for k, v in list(self._msgs_dict.items()):
                        if f"/{msg_id}" in k:
                            del self._msgs_dict[k]
                            self._msgs_dict[copied.link] = v
                            break
            except Exception as e:
                LOGGER.error(f"Failed to forward to {leech_dest}: {e}")
                await send_message(
                    self._listener.user_id,
                    f"Failed to forward to {leech_dest}\n{e}",
                )

    async def upload(self):
        await self._user_settings()
        res = await self._msg_to_reply()
        if not res:
            return
        await self._send_auto_post()
        is_log_del = False
        for dirpath, _, files in natsorted(await sync_to_async(walk, self._path)):
            if dirpath.strip().endswith("/yt-dlp-thumb"):
                continue
            if dirpath.strip().endswith("_mltbss"):
                await self._send_screenshots(dirpath, files)
                await rmtree(dirpath, ignore_errors=True)
                continue
            for file_ in natsorted(files):
                self._error = ""
                self._up_path = f_path = ospath.join(dirpath, file_)
                if not await aiopath.exists(self._up_path):
                    LOGGER.warning(f"{self._up_path} not found; skipping upload.")
                    continue
                try:
                    f_size = await aiopath.getsize(self._up_path)
                    self._total_files += 1
                    if f_size == 0:
                        LOGGER.error(
                            f"{self._up_path} size is zero, telegram don't upload zero size files"
                        )
                        self._corrupted += 1
                        continue
                    if self._listener.is_cancelled:
                        return
                    cap_mono = await self._prepare_file(file_, dirpath)
                    f_path = self._up_path
                    file_ = ospath.basename(self._up_path)
                    if self._last_msg_in_group:
                        group_lists = [
                            x for v in self._media_dict.values() for x in v.keys()
                        ]
                        match = re_match(r".+(?=\.0*\d+$)|.+(?=\.part\d+\..+$)", f_path)
                        if not match or match and match.group(0) not in group_lists:
                            for key, value in list(self._media_dict.items()):
                                for subkey, msgs in list(value.items()):
                                    if len(msgs) > 1:
                                        await self._send_media_group(subkey, key, msgs)
                    # Auto-merged episodes can exceed Telegram's bot limit even
                    # when each input episode was smaller.  Route every file
                    # above the bot limit through the Premium user session.
                    if f_size > TgClient.NON_PREMIUM_SPLIT_SIZE:
                        if not TgClient.user or not TgClient.IS_PREMIUM_USER:
                            raise ValueError(
                                "Merged file exceeds Telegram's 2 GB bot limit, "
                                "but the Premium user session is unavailable"
                            )
                        self._user_session = True
                        target = (
                            self._sent_msg
                            or getattr(self, "_log_msg", None)
                            or self._listener.message
                        )
                        if target and getattr(target, "chat", None) and getattr(target, "id", None):
                            try:
                                user_msg = await TgClient.user.get_messages(
                                    chat_id=target.chat.id,
                                    message_ids=target.id,
                                )
                                if user_msg is not None and getattr(user_msg, "chat", None):
                                    self._sent_msg = user_msg
                            except Exception as e:
                                LOGGER.warning(
                                    f"Cannot fetch message {target.id} via user session: {e}. Keeping current route."
                                )
                        LOGGER.info(
                            "Using Premium user session for large upload: %s (%s bytes)",
                            file_,
                            f_size,
                        )
                    elif self._listener.hybrid_leech and self._listener.user_transmission:
                        self._user_session = False
                        target = (
                            self._sent_msg
                            or getattr(self, "_log_msg", None)
                            or self._listener.message
                        )
                        if target and getattr(target, "chat", None) and getattr(target, "id", None):
                            try:
                                client_msg = await self._listener.client.get_messages(
                                    chat_id=target.chat.id,
                                    message_ids=target.id,
                                )
                                if client_msg is not None and getattr(client_msg, "chat", None):
                                    self._sent_msg = client_msg
                            except Exception as e:
                                LOGGER.warning(
                                    f"Cannot fetch message {target.id} via client: {e}. Keeping current route."
                                )
                    if not self._sent_msg or not getattr(self._sent_msg, "chat", None):
                        self._sent_msg = getattr(self, "_log_msg", None) or self._listener.message
                    self._last_msg_in_group = False
                    self._last_uploaded = 0
                    self._transfer_start_time = None
                    self._last_speed_update = 0.0
                    self._bytes_in_window = 0
                    self._current_speed = 0.0
                    await self._upload_file(cap_mono, file_, f_path)
                    if self._log_msg and not is_log_del and Config.CLEAN_LOG_MSG:
                        await delete_message(self._log_msg)
                        is_log_del = True
                    if self._listener.is_cancelled:
                        return
                    if (
                        not self._is_corrupted
                        and (self._listener.is_super_chat or self._listener.up_dest)
                        and not self._is_private
                        and self._sent_msg
                        and hasattr(self._sent_msg, "link")
                        and self._sent_msg.link
                    ):
                        self._msgs_dict[self._sent_msg.link] = file_
                    await sleep(1)
                except Exception as err:
                    if isinstance(err, RetryError):
                        LOGGER.info(
                            f"Total Attempts: {err.last_attempt.attempt_number}"
                        )
                        err = err.last_attempt.exception()
                    LOGGER.error(f"{err}. Path: {self._up_path}", exc_info=True)
                    self._error = str(err)
                    self._corrupted += 1
                    if self._listener.is_cancelled:
                        return
                if not self._listener.is_cancelled and await aiopath.exists(
                    self._up_path
                ):
                    await remove(self._up_path)
        for key, value in list(self._media_dict.items()):
            for subkey, msgs in list(value.items()):
                if len(msgs) > 1:
                    try:
                        await self._send_media_group(subkey, key, msgs)
                    except Exception as e:
                        LOGGER.info(
                            f"While sending media group at the end of task. Error: {e}"
                        )
        if self._listener.is_cancelled:
            return
        if self._total_files == 0:
            await self._listener.on_upload_error(
                "No files to upload. In case you have filled EXCLUDED_EXTENSIONS, then check if all files have those extensions or not."
            )
            return
        if self._total_files <= self._corrupted:
            await self._listener.on_upload_error(
                f"Files Corrupted or unable to upload. {self._error or 'Check logs!'}"
            )
            return
        await self._flush_deferred_copies()
        if self._listener.is_cancelled:
            return
        LOGGER.info(f"Leech Completed: {self._listener.name}")
        from ...ext_utils.performance import trim_memory
        trim_memory()
        await self._listener.on_upload_complete(
            None, self._msgs_dict, self._total_files, self._corrupted
        )
        return

    def _resolve_auragram_credentials(self, route, pyro_client):
        auth_kind = getattr(route, "auth_kind", "") or ""
        credential = getattr(route, "credential", "") or ""
        if auth_kind and credential:
            return auth_kind, credential
        if self._user_session and pyro_client == TgClient.user and Config.USER_SESSION_STRING:
            return "user", Config.USER_SESSION_STRING
        if pyro_client == TgClient.bot and Config.BOT_TOKEN:
            return "bot", Config.BOT_TOKEN
        token = getattr(pyro_client, "bot_token", "") or ""
        if token:
            return "bot", token
        return "", ""

    async def _try_auragram_upload(
        self,
        *,
        route,
        pyro_client,
        chat_id,
        key,
        cap_mono,
        thumb=None,
        duration=0,
        width=480,
        height=320,
        artist=None,
        title=None,
        reply_to_msg_id=None,
        top_msg_id=None,
    ):
        if not AuragramClient.enabled():
            return None
        auth_kind, credential = self._resolve_auragram_credentials(route, pyro_client)
        if not auth_kind or not credential:
            return None
        media_map = {
            "documents": "document",
            "videos": "video",
            "audios": "audio",
            "photos": "photo",
        }
        media_type = media_map.get(key, "document")
        workers = int(getattr(Config, "AURAGRAM_WORKERS", 8) or 8)
        pool_size = None
        if self._user_session:
            workers = max(workers, 28)
            pool_size = 28
        try:
            LOGGER.info(
                "Uploading via Auragram Rust engine (%s, workers=%s, pool_size=%s): %s",
                auth_kind,
                workers,
                pool_size or "auto",
                ospath.basename(self._up_path),
            )
            return await AuragramClient.upload_and_send(
                pyro_client=pyro_client,
                auth_kind=auth_kind,
                credential=credential,
                chat_id=chat_id,
                file_path=self._up_path,
                file_name=ospath.basename(self._up_path),
                media_type=media_type,
                thumb_path=thumb,
                pool_size=pool_size,
                caption_html=cap_mono,
                reply_to_msg_id=reply_to_msg_id,
                top_msg_id=top_msg_id,
                silent=True,
                duration=duration or 0,
                width=width or 480,
                height=height or 320,
                supports_streaming=True,
                performer=artist,
                title=title,
                workers=workers,
                progress_cb=self._upload_progress,
                is_cancelled=lambda: self._listener.is_cancelled,
            )
        except (FloodWait, FloodPremiumWait):
            raise
        except Exception as err:
            if self._listener.is_cancelled or str(err).lower() == "cancelled":
                raise
            LOGGER.warning(
                "Auragram upload failed (%s); falling back to wzgram for %s",
                err,
                ospath.basename(self._up_path),
            )
            self._last_uploaded = 0
            return None

    @retry(
        wait=wait_exponential(multiplier=2, min=4, max=8),
        stop=stop_after_attempt(3),
        retry=retry_if_exception(_retry_direct_upload),
    )
    async def _send_direct_file(
        self,
        route,
        key,
        cap_mono,
        thumb=None,
        duration=0,
        width=480,
        height=320,
        artist=None,
        title=None,
    ):
        chat_id = route.chat_id
        if not chat_id:
            chat_id = getattr(getattr(self, "_sent_msg", None), "chat", None)
            if hasattr(chat_id, "id"):
                chat_id = chat_id.id
        if not chat_id:
            chat_id = getattr(self._listener, "up_dest", None) or Config.LEECH_DUMP_CHAT
        thread_id = route.thread_id or getattr(self._listener, "chat_thread_id", None)
        sent = await self._try_auragram_upload(
            route=route,
            pyro_client=route.client,
            chat_id=chat_id,
            key=key,
            cap_mono=cap_mono,
            thumb=thumb,
            duration=duration,
            width=width,
            height=height,
            artist=artist,
            title=title,
            top_msg_id=thread_id,
        )
        if sent is not None:
            return sent
        common = {
            "chat_id": chat_id,
            "caption": cap_mono,
            "disable_notification": True,
            "message_thread_id": thread_id,
            "progress": self._upload_progress,
        }
        if key == "documents":
            return await route.client.send_document(
                document=self._up_path,
                thumb=thumb,
                **common,
            )
        if key == "videos":
            return await route.client.send_video(
                video=self._up_path,
                duration=duration,
                width=width,
                height=height,
                thumb=thumb,
                video_cover=thumb,
                supports_streaming=True,
                **common,
            )
        if key == "audios":
            return await route.client.send_audio(
                audio=self._up_path,
                duration=duration,
                performer=artist,
                title=title,
                thumb=thumb,
                **common,
            )
        return await route.client.send_photo(
            photo=self._up_path,
            **common,
        )

    async def _send_caption_followup(self, message, caption):
        plain = unescape(re_sub(r"<[^>]+>", "", str(caption or ""))).strip()
        while plain and not self._listener.is_cancelled:
            if len(plain) <= 4000:
                chunk, plain = plain, ""
            else:
                split_at = plain.rfind("\n", 0, 4000)
                if split_at < 1000:
                    split_at = 4000
                chunk, plain = plain[:split_at], plain[split_at:].lstrip()
            await message.reply_text(
                escape(chunk),
                quote=True,
                disable_web_page_preview=True,
                disable_notification=True,
            )

    async def _upload_file(
        self,
        cap_mono,
        file,
        o_path,
        force_document=False,
        caption_followup=None,
        transient_attempt=0,
    ):
        if not await aiopath.exists(o_path):
            LOGGER.warning(f"{o_path} disappeared before upload; skipping.")
            self._is_corrupted = True
            return

        if self._sent_msg is None or not hasattr(self._sent_msg, "chat") or self._sent_msg.chat is None:
            if hasattr(self, "_log_msg") and self._log_msg and hasattr(self._log_msg, "chat") and self._log_msg.chat:
                self._sent_msg = self._log_msg
            elif hasattr(self._listener, "message") and self._listener.message and hasattr(self._listener.message, "chat") and self._listener.message.chat:
                self._sent_msg = self._listener.message

        if self._sent_msg is None:
            LOGGER.error("Cannot upload: _sent_msg is None")
            await self._listener.on_upload_error(
                "Upload failed: Message not initialized"
            )
            return

        if not hasattr(self._sent_msg, "chat") or self._sent_msg.chat is None:
            LOGGER.error("Cannot upload: _sent_msg.chat is None")
            await self._listener.on_upload_error(
                "Upload failed: Invalid message object"
            )
            return

        if (
            self._thumb is not None
            and not await aiopath.exists(self._thumb)
            and self._thumb != "none"
        ):
            self._thumb = None
        thumb = self._thumb
        doc_thumb = None
        self._is_corrupted = False
        route = None
        key = ""
        if caption_followup is None and len(str(cap_mono or "")) > 1000:
            caption_followup = cap_mono
            cap_mono = f"<code>{escape(file[:900])}</code>"
        try:
            is_video, is_audio, is_image = await get_document_type(self._up_path)
            queued_for_media_group = False

            # Auto thumbnail order: custom thumb, TMDb poster/backdrop, then local media.
            if not is_image and thumb is None:
                auto_thumb_enabled = _to_bool(
                    self._listener.user_dict.get("AUTO_THUMBNAIL")
                    if "AUTO_THUMBNAIL" in self._listener.user_dict
                    else Config.AUTO_THUMBNAIL,
                    False,
                )
                thumbnail_mode = str(
                    self._listener.user_dict.get(
                        "THUMBNAIL_MODE", Config.THUMBNAIL_MODE
                    )
                    or "automatic"
                ).lower()
                if getattr(self._listener, "skip_auto_thumbnail", False):
                    auto_thumb_enabled = False
                if getattr(self._listener, "force_auto_thumbnail", False):
                    auto_thumb_enabled = True
                if auto_thumb_enabled or thumbnail_mode == "manual":
                    LOGGER.info(f"Auto-thumbnail enabled for: {file}")
                    try:
                        as_doc = self._listener.as_doc
                        if thumbnail_mode == "manual":
                            landscape = f"thumbnails/{self._listener.user_id}_landscape.jpg"
                            portrait = f"thumbnails/{self._listener.user_id}_poster.jpg"
                            preferred = portrait if as_doc else landscape
                            fallback = landscape if as_doc else portrait
                            if await aiopath.exists(preferred):
                                thumb = preferred
                            elif await aiopath.exists(fallback):
                                thumb = fallback
                            elif await aiopath.exists(
                                f"thumbnails/{self._listener.user_id}.jpg"
                            ):
                                thumb = f"thumbnails/{self._listener.user_id}.jpg"
                            if thumb:
                                LOGGER.info(f"Using manual thumbnail: {thumb}")
                        if thumb:
                            raise StopAsyncIteration
                        custom_name = getattr(self._listener, "custom_name", "")
                        orig_name = getattr(self._listener, "name", "") or file
                        thumb_lookup_name = choose_media_title_seed(
                            orig_name,
                            first_file=getattr(self._listener, "file_details", {}).get("first_file", ""),
                            file_caption=getattr(self._listener, "file_details", {}).get("caption", ""),
                            custom_name=custom_name,
                            link=getattr(self._listener, "source_url", ""),
                            merge_source_name=getattr(self._listener, "merge_source_name", ""),
                            prefer_filename=True,
                            source_filename=orig_name,
                        )
                        force_anime_thumb = (
                            getattr(self._listener, "force_anime_thumbnail", False)
                            or _to_bool(self._listener.user_dict.get("FORCE_ANIME_THUMBNAIL"), False)
                        )
                        rename_regex = (
                            self._listener.user_dict.get("lremname_regex")
                            or Config.LEECH_FILENAME_REMNAME_REGEX
                        )
                        if is_video:
                            thumb = await get_anime_landscape_thumbnail(
                                self._up_path,
                                thumb_lookup_name,
                                None,
                                rename_regex,
                                force_anime_thumb,
                            )
                        if thumb is None and is_video:
                            poster_url = await get_landscape_provider_thumbnail_url(
                                thumb_lookup_name, rename_regex
                            )
                            if poster_url:
                                tmdb_thumb = await download_image_thumb(
                                    poster_url, landscape=True
                                )
                                if tmdb_thumb:
                                    thumb = tmdb_thumb
                        elif thumb is None:
                            poster_url = await get_final_poster_url(
                                thumb_lookup_name, as_doc, rename_regex
                            )
                            if poster_url:
                                tmdb_thumb = await download_image_thumb(
                                    poster_url, landscape=not as_doc
                                )
                                if tmdb_thumb:
                                    thumb = tmdb_thumb
                        if thumb:
                            LOGGER.info(f"Auto-thumbnail selected: {thumb}")
                        else:
                            LOGGER.info(f"Auto-thumbnail provider lookup found no image for: {file}")
                    except StopAsyncIteration:
                        pass
                    except Exception as e:
                        LOGGER.warning(f"Auto-thumbnail failed: {e}")
                else:
                    LOGGER.info(f"Auto-thumbnail disabled for: {file}")
            elif not is_image and thumb:
                LOGGER.info(f"Using custom thumbnail for: {file}")

            if not is_image and thumb is None:
                file_name = ospath.splitext(file)[0]
                thumb_path = f"{self._path}/yt-dlp-thumb/{file_name}.jpg"
                if await aiopath.isfile(thumb_path):
                    thumb = thumb_path
                    LOGGER.info(f"Using yt-dlp thumbnail for: {file}")
                elif await aiopath.isfile(thumb_path.replace("/yt-dlp-thumb", "")):
                    thumb = thumb_path.replace("/yt-dlp-thumb", "")
                    LOGGER.info(f"Using adjacent thumbnail for: {file}")
                elif is_audio and not is_video:
                    thumb = await get_audio_thumbnail(self._up_path)
                    if thumb:
                        LOGGER.info(f"Using embedded audio thumbnail for: {file}")
                elif is_video:
                    # Provider artwork is optional.  A local frame keeps
                    # automatic thumbnails reliable for unknown releases,
                    # season lookup misses, and transient provider failures.
                    thumb = await get_video_thumbnail(self._up_path, None)
                    if thumb:
                        LOGGER.info(f"Using FFmpeg video-frame fallback for: {file}")

            private_text = " ".join(
                filter(
                    None,
                    [
                        file,
                        getattr(self._listener, "source_url", ""),
                        getattr(self._listener, "file_details", {}).get("caption", ""),
                    ],
                )
            )
            self._private_dump_only = bool(self._private_dump_only or private_dump_only(private_text))
            f_size = await aiopath.getsize(self._up_path)
            route = await starfallx_upload.acquire_route(self._listener, f_size)
            if f_size > TgClient.NON_PREMIUM_SPLIT_SIZE:
                if not TgClient.user or not TgClient.IS_PREMIUM_USER:
                    raise ValueError(
                        f"File size ({f_size} bytes) exceeds bot 2000 MiB limit, "
                        "and Premium user session is unavailable."
                    )
                if not route or not route.direct or route.client != TgClient.user:
                    dump_chat, thread_id = parse_dump_chat(
                        getattr(self._listener, "up_dest", None) or Config.LEECH_DUMP_CHAT
                    )
                    thread_id = getattr(self._listener, "chat_thread_id", None) or thread_id
                    route = UploadRoute(
                        "user",
                        "Premium User String Session",
                        TgClient.user,
                        chat_id=dump_chat,
                        thread_id=thread_id,
                    )
            self._active_route = route
            if getattr(route, "notice", ""):
                await send_message(self._listener.message, route.notice)

            if (
                self._listener.as_doc
                or force_document
                or (not is_video and not is_audio and not is_image)
            ):
                is_valid_archive = any(
                    file.lower().endswith(ext)
                    for ext in [".zip", ".rar", ".7z", ".tar", ".gz", ".iso"]
                )
                if (
                    not is_video
                    and not is_audio
                    and not is_image
                    and not is_valid_archive
                    and f_size < 15 * 1024 * 1024
                ):
                    LOGGER.error(
                        f"Rejecting corrupt non-media file upload as document: {file} ({f_size} bytes)"
                    )
                    self._is_corrupted = True
                    self._corrupted += 1
                    await starfallx_upload.release_route(route)
                    self._active_route = None
                    return
                key = "documents"
                if is_video and thumb is None:
                    thumb = await get_video_thumbnail(self._up_path, None)
                    if thumb:
                        LOGGER.info(f"Using FFmpeg document thumbnail for: {file}")

                if self._listener.is_cancelled:
                    await starfallx_upload.release_route(route)
                    self._active_route = None
                    return
                if thumb == "none":
                    thumb = None
                if thumb:
                    doc_thumb = await get_telegram_document_thumb(thumb)
                send_thumb = doc_thumb or thumb
                if route.direct:
                    self._sent_msg = await self._send_direct_file(
                        route, key, cap_mono, thumb=send_thumb
                    )
                else:
                    auragram_sent = await self._try_auragram_upload(
                        route=route,
                        pyro_client=self._sent_msg._client,
                        chat_id=self._sent_msg.chat.id,
                        key=key,
                        cap_mono=cap_mono,
                        thumb=send_thumb,
                        reply_to_msg_id=self._sent_msg.id,
                        top_msg_id=getattr(self._listener, "chat_thread_id", None),
                    )
                    if auragram_sent is not None:
                        self._sent_msg = auragram_sent
                    else:
                        self._sent_msg = await self._sent_msg.reply_document(
                            document=self._up_path,
                            quote=True,
                            thumb=send_thumb,
                            caption=cap_mono,
                            disable_notification=True,
                            progress=self._upload_progress,
                        )
            elif is_video:
                key = "videos"
                duration = (await get_media_info(self._up_path))[0]
                if thumb is None and self._listener.thumbnail_layout:
                    thumb = await get_multiple_frames_thumbnail(
                        self._up_path,
                        self._listener.thumbnail_layout,
                        self._listener.screen_shots,
                    )
                    if thumb:
                        LOGGER.info(f"Using layout thumbnail for: {file}")
                if thumb is None:
                    thumb = await get_video_thumbnail(self._up_path, duration)
                    if thumb:
                        LOGGER.info(f"Using FFmpeg video thumbnail for: {file}")
                if thumb is not None and thumb != "none":
                    thumb = await ensure_hd_video_thumb(thumb)

                vid_w, vid_h = await get_video_dimensions(self._up_path)
                width = vid_w or 1280
                height = vid_h or 720
                if self._listener.is_cancelled:
                    await starfallx_upload.release_route(route)
                    self._active_route = None
                    return
                if thumb == "none":
                    thumb = None
                if route.direct:
                    self._sent_msg = await self._send_direct_file(
                        route,
                        key,
                        cap_mono,
                        thumb=thumb,
                        duration=duration,
                        width=width,
                        height=height,
                    )
                else:
                    auragram_sent = await self._try_auragram_upload(
                        route=route,
                        pyro_client=self._sent_msg._client,
                        chat_id=self._sent_msg.chat.id,
                        key=key,
                        cap_mono=cap_mono,
                        thumb=thumb,
                        duration=duration,
                        width=width,
                        height=height,
                        reply_to_msg_id=self._sent_msg.id,
                        top_msg_id=getattr(self._listener, "chat_thread_id", None),
                    )
                    if auragram_sent is not None:
                        self._sent_msg = auragram_sent
                    else:
                        self._sent_msg = await self._sent_msg.reply_video(
                            video=self._up_path,
                            quote=True,
                            caption=cap_mono,
                            duration=duration,
                            width=width,
                            height=height,
                            thumb=thumb,
                            video_cover=thumb,
                            supports_streaming=True,
                            disable_notification=True,
                            progress=self._upload_progress,
                        )
            elif is_audio:
                key = "audios"
                duration, artist, title = await get_media_info(self._up_path)
                if self._listener.is_cancelled:
                    await starfallx_upload.release_route(route)
                    self._active_route = None
                    return
                if thumb == "none":
                    thumb = None
                if route.direct:
                    self._sent_msg = await self._send_direct_file(
                        route,
                        key,
                        cap_mono,
                        thumb=thumb,
                        duration=duration,
                        artist=artist,
                        title=title,
                    )
                else:
                    auragram_sent = await self._try_auragram_upload(
                        route=route,
                        pyro_client=self._sent_msg._client,
                        chat_id=self._sent_msg.chat.id,
                        key=key,
                        cap_mono=cap_mono,
                        thumb=thumb,
                        duration=duration,
                        artist=artist,
                        title=title,
                        reply_to_msg_id=self._sent_msg.id,
                        top_msg_id=getattr(self._listener, "chat_thread_id", None),
                    )
                    if auragram_sent is not None:
                        self._sent_msg = auragram_sent
                    else:
                        self._sent_msg = await self._sent_msg.reply_audio(
                            audio=self._up_path,
                            quote=True,
                            caption=cap_mono,
                            duration=duration,
                            performer=artist,
                            title=title,
                            thumb=thumb,
                            disable_notification=True,
                            progress=self._upload_progress,
                        )
            else:
                key = "photos"
                if self._listener.is_cancelled:
                    await starfallx_upload.release_route(route)
                    self._active_route = None
                    return
                if route.direct:
                    self._sent_msg = await self._send_direct_file(route, key, cap_mono)
                else:
                    auragram_sent = await self._try_auragram_upload(
                        route=route,
                        pyro_client=self._sent_msg._client,
                        chat_id=self._sent_msg.chat.id,
                        key=key,
                        cap_mono=cap_mono,
                        reply_to_msg_id=self._sent_msg.id,
                        top_msg_id=getattr(self._listener, "chat_thread_id", None),
                    )
                    if auragram_sent is not None:
                        self._sent_msg = auragram_sent
                    else:
                        self._sent_msg = await self._sent_msg.reply_photo(
                            photo=self._up_path,
                            quote=True,
                            caption=cap_mono,
                            disable_notification=True,
                            progress=self._upload_progress,
                        )

            if caption_followup and self._sent_msg:
                await self._send_caption_followup(self._sent_msg, caption_followup)
                caption_followup = ""

            if (
                not self._listener.is_cancelled
                and self._media_group
                and not route.direct
                and (self._sent_msg.video or self._sent_msg.document)
            ):
                key = "documents" if self._sent_msg.document else "videos"
                if match := re_match(r".+(?=\.0*\d+$)|.+(?=\.part\d+\..+$)", o_path):
                    pname = match.group(0)
                    if pname in self._media_dict[key].keys():
                        self._media_dict[key][pname].append(
                            [self._sent_msg.chat.id, self._sent_msg.id]
                        )
                    else:
                        self._media_dict[key][pname] = [
                            [self._sent_msg.chat.id, self._sent_msg.id]
                        ]
                    msgs = self._media_dict[key][pname]
                    if len(msgs) == 10:
                        await self._send_media_group(pname, key, msgs)
                    else:
                        self._last_msg_in_group = True
                    queued_for_media_group = True

            if self._sent_msg and not queued_for_media_group and not getattr(route, "direct_final", False):
                self._queue_deferred_copy(self._sent_msg)

            if (
                self._thumb is None
                and thumb is not None
                and not _is_permanent_thumb(thumb)
                and await aiopath.exists(thumb)
            ):
                await remove(thumb)
            if (
                doc_thumb
                and doc_thumb != thumb
                and not _is_permanent_thumb(doc_thumb)
                and await aiopath.exists(doc_thumb)
            ):
                await remove(doc_thumb)
            await starfallx_upload.release_route(route)
            self._active_route = None
        except (FloodWait, FloodPremiumWait) as f:
            LOGGER.warning(str(f))
            flood_wait = max(f.value + 1, f.value * get_tg_flood_wait_multiplier())
            await starfallx_upload.release_route(route, failed=bool(route and route.direct), flood_wait=flood_wait)
            self._active_route = None
            await sleep(flood_wait)
            if (
                self._thumb is None
                and thumb is not None
                and not _is_permanent_thumb(thumb)
                and await aiopath.exists(thumb)
            ):
                await remove(thumb)
            if (
                doc_thumb
                and doc_thumb != thumb
                and not _is_permanent_thumb(doc_thumb)
                and await aiopath.exists(doc_thumb)
            ):
                await remove(doc_thumb)
            return await self._upload_file(
                cap_mono,
                file,
                o_path,
                force_document,
                caption_followup,
            )
        except Exception as err:
            await starfallx_upload.release_route(route, failed=bool(route and route.direct))
            self._active_route = None
            if (
                self._thumb is None
                and thumb is not None
                and not _is_permanent_thumb(thumb)
                and await aiopath.exists(thumb)
            ):
                await remove(thumb)
            if (
                doc_thumb
                and doc_thumb != thumb
                and not _is_permanent_thumb(doc_thumb)
                and await aiopath.exists(doc_thumb)
            ):
                await remove(doc_thumb)
            err_type = "RPCError: " if isinstance(err, RPCError) else ""
            LOGGER.error(f"{err_type}{err}. Path: {self._up_path}", exc_info=True)
            err_str = f"{type(err).__name__}: {err}".upper()
            is_transient = any(
                m in err_str
                for m in (
                    "INTERDCCALL",
                    "TIMEOUT",
                    "CONNECTIONRESET",
                    "BROKENPIPE",
                    "NETWORK",
                    "CLIENTPAYLOADERROR",
                    "500 INTERNAL",
                    "502 BAD GATEWAY",
                    "503 SERVICE",
                )
            ) or isinstance(err, (TimeoutError, ConnectionResetError, BrokenPipeError))
            if is_transient and transient_attempt < 3:
                backoff = 2 ** (transient_attempt + 1)
                LOGGER.warning(
                    f"Transient upload error: {err}. Retrying attempt {transient_attempt + 2}/4 in {backoff}s..."
                )
                await sleep(backoff)
                return await self._upload_file(
                    cap_mono,
                    file,
                    o_path,
                    force_document,
                    caption_followup,
                    transient_attempt + 1,
                )
            if (
                isinstance(err, BadRequest)
                and key != "documents"
                and not any(
                    code in str(err).upper()
                    for code in PERMANENT_DESTINATION_ERRORS
                )
            ):
                LOGGER.error(f"Retrying As Document. Path: {self._up_path}")
                return await self._upload_file(
                    cap_mono,
                    file,
                    o_path,
                    True,
                    caption_followup,
                )
            raise err

    @property
    def is_uploading(self):
        return self._transfer_start_time is not None

    @property
    def speed(self):
        if not self._transfer_start_time or self._processed_bytes == 0:
            return 0
        if getattr(self, "_current_speed", 0.0) > 0:
            return self._current_speed
        try:
            elapsed = time() - self._transfer_start_time
            return self._processed_bytes / max(elapsed, 0.1)
        except ZeroDivisionError:
            return 0

    @property
    def processed_bytes(self):
        return self._processed_bytes

    async def cancel_task(self):
        self._listener.is_cancelled = True
        LOGGER.info(f"Cancelling Upload: {self._listener.name}")
        await self._listener.on_upload_error("your upload has been stopped!")
