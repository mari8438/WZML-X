# StarfallX Rust Engine Target (`starfallx-rust-v1.0`)

## Target Engines
1. **Download Engine — [DownloaderZone/Varno](https://github.com/DownloaderZone/Varno) (`v3.2.0`, Rust, GPL-2.0-or-later)**
   - Segmented HTTP, HTTPS, FTP, SFTP, and Metalink downloads over loopback JSON-RPC (`127.0.0.1:6800/jsonrpc`, authenticated via `VARNO_RPC_SECRET`).
   - Launched by `setpkgs.sh` when `USE_VARNO = True` and `varno` is installed on `PATH`.
   - **Torrent / Magnet Routing**: Varno excludes BitTorrent and DHT since v2.0. When `USE_VARNO = True`, magnet links and `.torrent` inputs passed through `aria2_download.py` automatically delegate to `qBittorrent-nox` (`add_qb_torrent`).
   - **Fallback**: Set `USE_VARNO = False` (or omit `varno` binary) to fall back to `aria2c`.

2. **BitTorrent / Magnet Engine — [ikatson/rqbit](https://github.com/ikatson/rqbit) (`v9.1.0`, Rust, Apache-2.0)**
   - Replaces `qbittorrent-nox` over `127.0.0.1:8090` (`USE_RQBIT = True`) with an `aioqbt`-compatible HTTP shim in `bot/core/rqbit_client.py` (used by both the bot and `web/wserver.py`).
   - Supports magnets, `.torrent` files, DHT, uTP, selective files (`update_only_files`), session persistence (`configs/rqbit/`), fastresume, pause/start/delete/forget, and global rate limits.
   - **Fallback**: Set `USE_RQBIT = False` (or omit `rqbit` binary) to fall back to `qbittorrent-nox`.

3. **Upload Engine — [irisXDR/auragram](https://github.com/irisXDR/auragram) (`v1.1.0`, Rust 2024, AGPL-3.0-or-later)**
   - Dedicated loopback Rust MTProto daemon in `rust/auragram-uploader/` (`127.0.0.1:6810`, authenticated via `AURAGRAM_RPC_SECRET`).
   - Supports both PyroBlack/Pyrogram/wzgram string sessions (`USER_SESSION_STRING`, 4 GB Premium uploads) and bot tokens (`BOT_TOKEN`, `HELPER_TOKENS`) with pure-Rust `redb` session persistence under `configs/auragram/`.
   - Streams NDJSON upload progress back into `TelegramUploader._upload_progress`, supports HTML caption parsing (`auragram::entities::parse_html`), thumbnails, video/audio metadata, forum topics (`top_msg_id`), `FloodWait` propagation, and instant job cancellation.
   - **Fallback**: Set `USE_AURAGRAM = False` (or if `auragram-uploader` is unavailable/errors) to fall back cleanly to `wzgram`.

## Build Instructions (Linux, Rust >= 1.89)
```bash
# 1. Varno downloader
git clone --depth 1 https://github.com/DownloaderZone/Varno.git /tmp/varno
cargo build --release --locked --manifest-path /tmp/varno/Cargo.toml
install -m 0755 /tmp/varno/target/release/varno ~/.local/bin/varno

# 2. Auragram uploader daemon
cargo build --release --manifest-path rust/auragram-uploader/Cargo.toml
install -m 0755 rust/auragram-uploader/target/release/auragram-uploader ~/.local/bin/auragram-uploader
```

## Config Keys (`bot/core/config_manager.py`)
| Key | Default | Description |
| :--- | :--- | :--- |
| `USE_VARNO` | `True` | Use Varno Rust downloader for HTTP(S)/FTP/SFTP/Metalink |
| `VARNO_BIN` | `"varno"` | Path or binary name for Varno |
| `VARNO_RPC_SECRET` | `""` | Optional RPC secret (auto-generated into `configs/ac/varno.secret` when blank) |
| `USE_AURAGRAM` | `True` | Use Auragram Rust MTProto upload daemon |
| `AURAGRAM_BIN` | `"auragram-uploader"` | Path or binary name for Auragram daemon |
| `AURAGRAM_LISTEN` | `"127.0.0.1:6810"` | Loopback bind address for Auragram daemon |
| `AURAGRAM_RPC_SECRET` | `""` | Optional bearer token (ephemeral token generated if blank) |
| `AURAGRAM_SESSION_DIR` | `"configs/auragram"` | Directory for pure-Rust `redb` session files (`0700`) |
| `AURAGRAM_WORKERS` | `4` | Parallel MTProto upload workers (1–8) |

## Future Phases (Full-Rust Migration Roadmap)
1. **Phase 1 (Current)**: Hybrid Python orchestrator + Varno (downloads) + Auragram (uploads) + `qBittorrent-nox` (torrents/magnets).
2. **Phase 2**: Move Telegram downloads (`telegram_download.py`) and media-group uploads onto `auragram-uploader`.
3. **Phase 3**: Port core bot dispatcher, status cards, settings, and MongoDB/SQLite state into a single Rust binary reusing `auragram` + `varno` library crates.
