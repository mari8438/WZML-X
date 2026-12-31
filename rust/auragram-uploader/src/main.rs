use auragram::{
    Client, ClientError, ClientParams, StoredSession, TransferOptions, UploadedFile,
    entities::parse_html,
    functions,
    storage::Storage,
    types,
    upload_file, upload_file_with_progress,
};
use axum::{
    Json, Router,
    body::Body,
    extract::State,
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use dashmap::DashMap;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    net::SocketAddr,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use subtle::ConstantTimeEq;
use tokio::sync::{Mutex, mpsc};
use tokio_stream::wrappers::ReceiverStream;
use tokio_util::sync::CancellationToken;

#[derive(Clone)]
struct AppState {
    secret: Arc<Vec<u8>>,
    session_dir: PathBuf,
    clients: Arc<DashMap<String, Arc<Client>>>,
    connect_lock: Arc<Mutex<()>>,
    jobs: Arc<DashMap<String, CancellationToken>>,
}

#[derive(Deserialize)]
struct PeerSpec {
    kind: String, // "channel" | "chat" | "user" | "self"
    id: i64,
    #[serde(default)]
    access_hash: i64,
}

#[derive(Deserialize)]
struct UploadRequest {
    job_id: String,
    auth_kind: String, // "bot" | "user"
    credential: String,
    api_id: i32,
    api_hash: String,
    #[serde(default = "default_dc")]
    dc_id: u8,
    peer: PeerSpec,
    #[serde(default)]
    reply_to_msg_id: Option<i32>,
    #[serde(default)]
    top_msg_id: Option<i32>,
    #[serde(default = "default_true")]
    silent: bool,
    file_path: String,
    file_name: String,
    #[serde(default)]
    mime_type: Option<String>,
    media_type: String, // "document" | "video" | "audio" | "photo"
    #[serde(default)]
    thumb_path: Option<String>,
    #[serde(default)]
    caption_html: String,
    #[serde(default)]
    duration: f64,
    #[serde(default)]
    width: i32,
    #[serde(default)]
    height: i32,
    #[serde(default = "default_true")]
    supports_streaming: bool,
    #[serde(default)]
    performer: Option<String>,
    #[serde(default)]
    title: Option<String>,
    #[serde(default)]
    workers: Option<usize>,
    #[serde(default)]
    pool_size: Option<usize>,
}

#[derive(Deserialize)]
struct CancelRequest {
    job_id: String,
}

#[derive(Deserialize)]
struct WarmupRequest {
    auth_kind: String, // "bot" | "user"
    credential: String,
    api_id: i32,
    api_hash: String,
    #[serde(default = "default_dc")]
    dc_id: u8,
}

#[derive(Serialize)]
struct NdjsonEvent {
    event: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    uploaded: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    total: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    chat_id: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    message_id: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    file_size: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    flood_wait: Option<u64>,
}

fn default_dc() -> u8 {
    2
}

fn default_true() -> bool {
    true
}

fn client_key(auth_kind: &str, api_id: i32, credential: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(auth_kind.as_bytes());
    hasher.update(b":");
    hasher.update(api_id.to_string().as_bytes());
    hasher.update(b":");
    hasher.update(credential.trim().as_bytes());
    let digest = hasher.finalize();
    hex::encode(&digest[..16])
}

fn check_auth(headers: &HeaderMap, expected: &[u8]) -> bool {
    let Some(raw) = headers.get("authorization").and_then(|v| v.to_str().ok()) else {
        return false;
    };
    let Some(token) = raw.strip_prefix("Bearer ") else {
        return false;
    };
    let got = token.as_bytes();
    got.len() == expected.len() && bool::from(got.ct_eq(expected))
}

fn build_input_peer(spec: &PeerSpec) -> Result<types::InputPeer, String> {
    match spec.kind.as_str() {
        "self" => Ok(types::InputPeer::InputPeerSelf(types::ctor::InputPeerSelf {})),
        "channel" => Ok(types::InputPeer::InputPeerChannel(
            types::ctor::InputPeerChannel {
                channel_id: spec.id,
                access_hash: spec.access_hash,
            },
        )),
        "chat" => Ok(types::InputPeer::InputPeerChat(types::ctor::InputPeerChat {
            chat_id: spec.id,
        })),
        "user" => Ok(types::InputPeer::InputPeerUser(types::ctor::InputPeerUser {
            user_id: spec.id,
            access_hash: spec.access_hash,
        })),
        other => Err(format!("Unsupported peer kind: {other}")),
    }
}

fn chat_id_from_peer(spec: &PeerSpec) -> i64 {
    match spec.kind.as_str() {
        "channel" => -(1_000_000_000_000i64 + spec.id),
        "chat" => -spec.id,
        _ => spec.id,
    }
}

fn parse_flood_wait(err_msg: &str) -> Option<u64> {
    let upper = err_msg.to_uppercase();
    for marker in ["FLOOD_WAIT_", "FLOOD_PREMIUM_WAIT_"] {
        if let Some(pos) = upper.find(marker) {
            let tail = &upper[pos + marker.len()..];
            let digits: String = tail.chars().take_while(|c| c.is_ascii_digit()).collect();
            if let Ok(sec) = digits.parse::<u64>() {
                return Some(sec);
            }
        }
    }
    None
}

fn extract_message_id(updates: &types::Updates) -> Option<i32> {
    match updates {
        types::Updates::Updates(value) => {
            for u in &value.updates {
                match u {
                    types::Update::UpdateNewMessage(m) => {
                        if let types::Message::Message(msg) = m.message.as_ref() {
                            return Some(msg.id);
                        }
                    }
                    types::Update::UpdateNewChannelMessage(m) => {
                        if let types::Message::Message(msg) = m.message.as_ref() {
                            return Some(msg.id);
                        }
                    }
                    types::Update::UpdateMessageID(m) => return Some(m.id),
                    _ => {}
                }
            }
            None
        }
        types::Updates::UpdatesCombined(value) => {
            for u in &value.updates {
                match u {
                    types::Update::UpdateNewMessage(m) => {
                        if let types::Message::Message(msg) = m.message.as_ref() {
                            return Some(msg.id);
                        }
                    }
                    types::Update::UpdateNewChannelMessage(m) => {
                        if let types::Message::Message(msg) = m.message.as_ref() {
                            return Some(msg.id);
                        }
                    }
                    types::Update::UpdateMessageID(m) => return Some(m.id),
                    _ => {}
                }
            }
            None
        }
        types::Updates::UpdateShortSentMessage(m) => Some(m.id),
        _ => None,
    }
}

async fn get_or_connect_client(
    state: &AppState,
    auth_kind: &str,
    api_id: i32,
    api_hash: &str,
    credential: &str,
    dc_id: u8,
) -> Result<Arc<Client>, String> {
    let key = client_key(auth_kind, api_id, credential);
    if let Some(existing) = state.clients.get(&key) {
        return Ok(existing.value().clone());
    }
    let _guard = state.connect_lock.lock().await;
    if let Some(existing) = state.clients.get(&key) {
        return Ok(existing.value().clone());
    }

    std::fs::create_dir_all(&state.session_dir)
        .map_err(|e| format!("Failed to create session dir: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&state.session_dir, std::fs::Permissions::from_mode(0o700));
    }
    let db_path = state.session_dir.join(format!("{key}.redb"));
    let storage = Arc::new(
        Storage::open(&db_path).map_err(|e| format!("Failed to open redb session DB: {e}"))?,
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&db_path, std::fs::Permissions::from_mode(0o600));
    }

    let params = ClientParams {
        device_model: "StarfallX Auragram".into(),
        ..ClientParams::default()
    };

    let client = match auth_kind {
        "user" => {
            let stored = StoredSession::parse(credential.trim())
                .map_err(|e| format!("Invalid user session string: {e}"))?;
            Client::connect(storage, stored, params)
                .await
                .map_err(|e| format!("Auragram user connect failed: {e}"))?
        }
        "bot" => Client::connect_bot_cached(
            storage,
            api_id,
            api_hash.trim().to_string(),
            credential.trim().to_string(),
            dc_id.clamp(1, 5),
            params,
        )
        .await
        .map_err(|e| format!("Auragram bot connect failed: {e}"))?,
        other => return Err(format!("Unsupported auth_kind: {other}")),
    };

    state.clients.insert(key, client.clone());
    Ok(client)
}

fn format_client_err(err: ClientError) -> String {
    err.to_string()
}

async fn upload_thumb_if_present(
    client: Arc<Client>,
    thumb_path: Option<&str>,
    options: &TransferOptions,
) -> Option<Box<types::InputFile>> {
    let raw = thumb_path?.trim();
    if raw.is_empty() || raw.eq_ignore_ascii_case("none") {
        return None;
    }
    let path = Path::new(raw);
    if !path.is_file() {
        return None;
    }
    let thumb_opts = TransferOptions {
        workers: 1,
        ..options.clone()
    };
    let name = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("thumb.jpg")
        .to_string();
    match upload_file(client, path, name, thumb_opts).await {
        Ok(up) => Some(Box::new(up.input_file)),
        Err(e) => {
            eprintln!("[auragram-uploader] thumb upload skipped: {e}");
            None
        }
    }
}

fn make_ndjson_line(ev: &NdjsonEvent) -> Result<bytes::Bytes, std::io::Error> {
    let mut s = serde_json::to_string(ev).unwrap_or_else(|_| r#"{"event":"error","error":"serialize"}"#.into());
    s.push('\n');
    Ok(bytes::Bytes::from(s))
}

async fn run_upload_job(
    state: AppState,
    req: UploadRequest,
    cancel: CancellationToken,
    tx: mpsc::Sender<Result<bytes::Bytes, std::io::Error>>,
) {
    let send_ev = |ev: NdjsonEvent| {
        let _ = tx.try_send(make_ndjson_line(&ev));
    };

    let peer = match build_input_peer(&req.peer) {
        Ok(p) => p,
        Err(e) => {
            let _ = tx
                .send(make_ndjson_line(&NdjsonEvent {
                    event: "error",
                    uploaded: None,
                    total: None,
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: Some(e),
                    flood_wait: None,
                }))
                .await;
            return;
        }
    };

    let file_path = PathBuf::from(&req.file_path);
    if !file_path.is_file() {
        let _ = tx
            .send(make_ndjson_line(&NdjsonEvent {
                event: "error",
                uploaded: None,
                total: None,
                chat_id: None,
                message_id: None,
                file_size: None,
                error: Some(format!("File not found: {}", req.file_path)),
                flood_wait: None,
            }))
            .await;
        return;
    }

    let client = match tokio::select! {
        _ = cancel.cancelled() => Err("cancelled".to_string()),
        res = get_or_connect_client(
            &state,
            &req.auth_kind,
            req.api_id,
            &req.api_hash,
            &req.credential,
            req.dc_id,
        ) => res,
    } {
        Ok(c) => c,
        Err(e) => {
            let fw = parse_flood_wait(&e);
            let _ = tx
                .send(make_ndjson_line(&NdjsonEvent {
                    event: "error",
                    uploaded: None,
                    total: None,
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: Some(e),
                    flood_wait: fw,
                }))
                .await;
            return;
        }
    };

    let workers = req.workers.unwrap_or(16).clamp(1, 64);
    let pool_size = req.pool_size.map(|n| n.clamp(1, 64));
    let options = TransferOptions {
        workers,
        pool_size,
        timeout: Duration::from_secs(120),
        ..TransferOptions::default()
    };

    let mime_type = req
        .mime_type
        .clone()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| {
            mime_guess::from_path(&req.file_name)
                .first_or_octet_stream()
                .essence_str()
                .to_string()
        });

    let last_emit = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
    let last_emit_cb = last_emit.clone();
    let progress_tx = tx.clone();

    let upload_fut = upload_file_with_progress(
        client.clone(),
        &file_path,
        req.file_name.clone(),
        options.clone(),
        move |prog| {
            let prev = last_emit_cb.load(std::sync::atomic::Ordering::Relaxed);
            if prog.uploaded_bytes >= prog.total_bytes
                || prog.uploaded_bytes.saturating_sub(prev) >= 512 * 1024
            {
                last_emit_cb.store(prog.uploaded_bytes, std::sync::atomic::Ordering::Relaxed);
                let _ = progress_tx.try_send(make_ndjson_line(&NdjsonEvent {
                    event: "progress",
                    uploaded: Some(prog.uploaded_bytes),
                    total: Some(prog.total_bytes),
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: None,
                    flood_wait: None,
                }));
            }
        },
    );

    let uploaded: UploadedFile = match tokio::select! {
        _ = cancel.cancelled() => {
            send_ev(NdjsonEvent {
                event: "error",
                uploaded: None,
                total: None,
                chat_id: None,
                message_id: None,
                file_size: None,
                error: Some("cancelled".into()),
                flood_wait: None,
            });
            return;
        }
        res = upload_fut => res,
    } {
        Ok(u) => u,
        Err(e) => {
            let msg = e.to_string();
            let fw = parse_flood_wait(&msg);
            let _ = tx
                .send(make_ndjson_line(&NdjsonEvent {
                    event: "error",
                    uploaded: None,
                    total: None,
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: Some(msg),
                    flood_wait: fw,
                }))
                .await;
            return;
        }
    };

    let thumb = if req.media_type == "photo" {
        None
    } else {
        tokio::select! {
            _ = cancel.cancelled() => {
                send_ev(NdjsonEvent {
                    event: "error",
                    uploaded: None,
                    total: None,
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: Some("cancelled".into()),
                    flood_wait: None,
                });
                return;
            }
            res = upload_thumb_if_present(client.clone(), req.thumb_path.as_deref(), &options) => res,
        }
    };

    let parsed = parse_html(&req.caption_html);
    let entities = if parsed.entities.is_empty() {
        None
    } else {
        Some(parsed.entities)
    };

    let media = match req.media_type.as_str() {
        "photo" => types::InputMedia::InputMediaUploadedPhoto(types::ctor::InputMediaUploadedPhoto {
            spoiler: false,
            live_photo: false,
            file: Box::new(uploaded.input_file),
            stickers: None,
            ttl_seconds: None,
            video: None,
        }),
        "video" => types::InputMedia::InputMediaUploadedDocument(
            types::ctor::InputMediaUploadedDocument {
                nosound_video: false,
                force_file: false,
                spoiler: false,
                file: Box::new(uploaded.input_file),
                thumb,
                mime_type: if mime_type.starts_with("video/") {
                    mime_type
                } else {
                    "video/mp4".into()
                },
                attributes: vec![
                    types::DocumentAttribute::DocumentAttributeFilename(
                        types::ctor::DocumentAttributeFilename {
                            file_name: req.file_name.clone(),
                        },
                    ),
                    types::DocumentAttribute::DocumentAttributeVideo(
                        types::ctor::DocumentAttributeVideo {
                            round_message: false,
                            supports_streaming: req.supports_streaming,
                            nosound: false,
                            duration: req.duration.max(0.0),
                            w: req.width.max(1),
                            h: req.height.max(1),
                            preload_prefix_size: None,
                            video_start_ts: None,
                            video_codec: None,
                        },
                    ),
                ],
                stickers: None,
                video_cover: None,
                video_timestamp: None,
                ttl_seconds: None,
            },
        ),
        "audio" => types::InputMedia::InputMediaUploadedDocument(
            types::ctor::InputMediaUploadedDocument {
                nosound_video: false,
                force_file: false,
                spoiler: false,
                file: Box::new(uploaded.input_file),
                thumb,
                mime_type: if mime_type.starts_with("audio/") {
                    mime_type
                } else {
                    "audio/mpeg".into()
                },
                attributes: vec![
                    types::DocumentAttribute::DocumentAttributeFilename(
                        types::ctor::DocumentAttributeFilename {
                            file_name: req.file_name.clone(),
                        },
                    ),
                    types::DocumentAttribute::DocumentAttributeAudio(
                        types::ctor::DocumentAttributeAudio {
                            voice: false,
                            duration: req.duration.max(0.0).round() as i32,
                            title: req.title.clone().filter(|s| !s.is_empty()),
                            performer: req.performer.clone().filter(|s| !s.is_empty()),
                            waveform: None,
                        },
                    ),
                ],
                stickers: None,
                video_cover: None,
                video_timestamp: None,
                ttl_seconds: None,
            },
        ),
        _ => types::InputMedia::InputMediaUploadedDocument(
            types::ctor::InputMediaUploadedDocument {
                nosound_video: false,
                force_file: true,
                spoiler: false,
                file: Box::new(uploaded.input_file),
                thumb,
                mime_type,
                attributes: vec![types::DocumentAttribute::DocumentAttributeFilename(
                    types::ctor::DocumentAttributeFilename {
                        file_name: req.file_name.clone(),
                    },
                )],
                stickers: None,
                video_cover: None,
                video_timestamp: None,
                ttl_seconds: None,
            },
        ),
    };

    let reply_to = match (req.reply_to_msg_id, req.top_msg_id) {
        (Some(reply_id), top_id) if reply_id > 0 => Some(Box::new(
            types::InputReplyTo::InputReplyToMessage(types::ctor::InputReplyToMessage {
                reply_to_msg_id: reply_id,
                top_msg_id: top_id.filter(|t| *t > 1 && *t != reply_id),
                reply_to_peer_id: None,
                quote_text: None,
                quote_entities: None,
                quote_offset: None,
                monoforum_peer_id: None,
                todo_item_id: None,
                poll_option: None,
                quote_rich: None,
            }),
        )),
        (None, Some(top_id)) if top_id > 1 => Some(Box::new(
            types::InputReplyTo::InputReplyToMessage(types::ctor::InputReplyToMessage {
                reply_to_msg_id: top_id,
                top_msg_id: None,
                reply_to_peer_id: None,
                quote_text: None,
                quote_entities: None,
                quote_offset: None,
                monoforum_peer_id: None,
                todo_item_id: None,
                poll_option: None,
                quote_rich: None,
            }),
        )),
        _ => None,
    };

    let query = functions::MessagesSendMedia {
        silent: req.silent,
        background: false,
        clear_draft: false,
        noforwards: false,
        update_stickersets_order: false,
        invert_media: false,
        allow_paid_floodskip: false,
        peer: Box::new(peer),
        reply_to,
        media: Box::new(media),
        message: parsed.text,
        random_id: rand::random(),
        reply_markup: None,
        entities,
        schedule_date: None,
        schedule_repeat_period: None,
        send_as: None,
        quick_reply_shortcut: None,
        effect: None,
        allow_paid_stars: None,
        suggested_post: None,
    };

    let send_res = client
        .invoke::<_, types::Updates>(&query, Duration::from_secs(90))
        .await
        .map_err(format_client_err);

    match send_res {
        Ok(updates) => {
            let msg_id = extract_message_id(&updates);
            if let Some(id) = msg_id {
                let _ = tx
                    .send(make_ndjson_line(&NdjsonEvent {
                        event: "done",
                        uploaded: Some(uploaded.size),
                        total: Some(uploaded.size),
                        chat_id: Some(chat_id_from_peer(&req.peer)),
                        message_id: Some(id),
                        file_size: Some(uploaded.size),
                        error: None,
                        flood_wait: None,
                    }))
                    .await;
            } else {
                let _ = tx
                    .send(make_ndjson_line(&NdjsonEvent {
                        event: "error",
                        uploaded: None,
                        total: None,
                        chat_id: None,
                        message_id: None,
                        file_size: None,
                        error: Some("Telegram SendMedia returned no message_id".into()),
                        flood_wait: None,
                    }))
                    .await;
            }
        }
        Err(e) => {
            let fw = parse_flood_wait(&e);
            let _ = tx
                .send(make_ndjson_line(&NdjsonEvent {
                    event: "error",
                    uploaded: None,
                    total: None,
                    chat_id: None,
                    message_id: None,
                    file_size: None,
                    error: Some(e),
                    flood_wait: fw,
                }))
                .await;
        }
    }
}

async fn health() -> impl IntoResponse {
    Json(serde_json::json!({
        "status": "ok",
        "engine": "auragram",
        "version": env!("CARGO_PKG_VERSION")
    }))
}

async fn handle_upload(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<UploadRequest>,
) -> Response {
    if !check_auth(&headers, &state.secret) {
        return (
            StatusCode::UNAUTHORIZED,
            Json(serde_json::json!({"error": "unauthorized"})),
        )
            .into_response();
    }

    let (tx, rx) = mpsc::channel::<Result<bytes::Bytes, std::io::Error>>(128);
    let cancel = CancellationToken::new();
    let job_id = req.job_id.clone();
    state.jobs.insert(job_id.clone(), cancel.clone());
    let jobs = state.jobs.clone();
    let state_bg = state.clone();

    tokio::spawn(async move {
        run_upload_job(state_bg, req, cancel, tx).await;
        jobs.remove(&job_id);
    });

    Response::builder()
        .status(StatusCode::OK)
        .header("content-type", "application/x-ndjson")
        .body(Body::from_stream(ReceiverStream::new(rx)))
        .unwrap()
}

async fn handle_cancel(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<CancelRequest>,
) -> impl IntoResponse {
    if !check_auth(&headers, &state.secret) {
        return (
            StatusCode::UNAUTHORIZED,
            Json(serde_json::json!({"error": "unauthorized"})),
        );
    }
    let cancelled = if let Some((_, token)) = state.jobs.remove(&req.job_id) {
        token.cancel();
        true
    } else {
        false
    };
    (StatusCode::OK, Json(serde_json::json!({ "cancelled": cancelled })))
}

async fn handle_warmup(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<WarmupRequest>,
) -> impl IntoResponse {
    if !check_auth(&headers, &state.secret) {
        return (
            StatusCode::UNAUTHORIZED,
            Json(serde_json::json!({"error": "unauthorized"})),
        );
    }
    match get_or_connect_client(
        &state,
        &req.auth_kind,
        req.api_id,
        &req.api_hash,
        &req.credential,
        req.dc_id,
    )
    .await
    {
        Ok(_) => (StatusCode::OK, Json(serde_json::json!({"ok": true, "cached_clients": state.clients.len()}))),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"ok": false, "error": e})),
        ),
    }
}

async fn run_check_session() -> Result<(), Box<dyn std::error::Error>> {
    let auth_kind = std::env::var("AUTH_KIND")?;
    let credential = std::env::var("CREDENTIAL")?;
    let api_id: i32 = std::env::var("API_ID")?.parse()?;
    let api_hash = std::env::var("API_HASH")?;
    let session_dir = PathBuf::from(
        std::env::var("AURAGRAM_SESSION_DIR").unwrap_or_else(|_| "configs/auragram".into()),
    );
    let state = AppState {
        secret: Arc::new(Vec::new()),
        session_dir,
        clients: Arc::new(DashMap::new()),
        connect_lock: Arc::new(Mutex::new(())),
        jobs: Arc::new(DashMap::new()),
    };
    let client = get_or_connect_client(&state, &auth_kind, api_id, &api_hash, &credential, 2).await?;
    let types::User::User(me) = client.me().await? else {
        return Err("Empty Telegram profile".into());
    };
    println!(
        "{}",
        serde_json::json!({
            "ok": true,
            "auth_kind": auth_kind,
            "id": me.id,
            "username": me.username,
            "is_premium": me.premium
        })
    );
    Ok(())
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    if std::env::args().nth(1).as_deref() == Some("--check-session") {
        return run_check_session().await;
    }

    let secret = std::env::var("AURAGRAM_RPC_SECRET")
        .map_err(|_| "AURAGRAM_RPC_SECRET must be set and non-empty")?;
    if secret.trim().is_empty() {
        return Err("AURAGRAM_RPC_SECRET must be non-empty".into());
    }
    let listen = std::env::var("AURAGRAM_LISTEN").unwrap_or_else(|_| "127.0.0.1:6810".into());
    let addr: SocketAddr = listen.parse()?;
    if !addr.ip().is_loopback() {
        return Err("AURAGRAM_LISTEN must be a loopback address".into());
    }
    let session_dir = PathBuf::from(
        std::env::var("AURAGRAM_SESSION_DIR").unwrap_or_else(|_| "configs/auragram".into()),
    );
    let state = AppState {
        secret: Arc::new(secret.into_bytes()),
        session_dir,
        clients: Arc::new(DashMap::new()),
        connect_lock: Arc::new(Mutex::new(())),
        jobs: Arc::new(DashMap::new()),
    };

    let app = Router::new()
        .route("/health", get(health))
        .route("/warmup", post(handle_warmup))
        .route("/upload", post(handle_upload))
        .route("/cancel", post(handle_cancel))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind(addr).await?;
    println!("[auragram-uploader] listening on http://{addr}");
    axum::serve(listener, app).await?;
    Ok(())
}
