import hashlib
import logging
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests
import torch
import whisper
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
DB_PATH = DATA_DIR / "db.sqlite"
TMP_DIR = DATA_DIR / "tmp"
MODEL_NAME = os.environ.get("WHISPER_MODEL", "base")
MAX_DURATION_SECONDS = float(os.environ.get("MAX_DURATION_SECONDS", "0") or 0)
CHUNK_SECONDS = int(float(os.environ.get("CHUNK_SECONDS", "300") or 300))
INITIAL_PROMPT = "请使用简体中文"
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu").lower()

STATUS_LABELS = {
    "queued": "排队中",
    "downloading": "下载中",
    "transcoding": "转码中",
    "transcribing": "识别中",
    "completed": "完成",
    "failed": "失败",
}
PROCESSING_STATUSES = {"queued", "downloading", "transcoding", "transcribing"}

_db_lock = threading.Lock()
_active_tasks = {}
_active_tasks_lock = threading.Lock()
_model = None
_model_lock = threading.Lock()

app = FastAPI()
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("extract_lyric")


def _now() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    _ensure_dirs()
    with _db_lock:
        with _connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    url_hash TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error_msg TEXT,
                    duration REAL,
                    lang TEXT,
                    model TEXT,
                    download_progress REAL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER NOT NULL,
                    start REAL NOT NULL,
                    end REAL NOT NULL,
                    text TEXT NOT NULL,
                    confidence REAL,
                    FOREIGN KEY(task_id) REFERENCES tasks(id)
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_segments_task_id ON segments(task_id);"
            )
            columns = [
                row["name"]
                for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
            ]
            if "download_progress" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN download_progress REAL;")


def _hash_url(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def get_task_by_hash(url_hash: str):
    with _db_lock:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE url_hash = ?", (url_hash,)
            ).fetchone()
    return row


def get_task_by_id(task_id: int):
    with _db_lock:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return row


def create_task(url: str, url_hash: str) -> int:
    with _db_lock:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (url, url_hash, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (url, url_hash, "queued", _now(), _now()),
            )
            task_id = cur.lastrowid
    return int(task_id)


def update_task(
    task_id: int,
    status: str,
    error_msg: Optional[str] = None,
    duration: Optional[float] = None,
    lang: Optional[str] = None,
    model: Optional[str] = None,
) -> None:
    fields = ["status = ?", "updated_at = ?"]
    params = [status, _now()]
    if error_msg is not None:
        fields.append("error_msg = ?")
        params.append(error_msg)
    if duration is not None:
        fields.append("duration = ?")
        params.append(duration)
    if lang is not None:
        fields.append("lang = ?")
        params.append(lang)
    if model is not None:
        fields.append("model = ?")
        params.append(model)
    params.append(task_id)

    with _db_lock:
        with _connect() as conn:
            conn.execute(
                f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", tuple(params)
            )


def update_download_progress(task_id: int, progress: Optional[float]) -> None:
    with _db_lock:
        with _connect() as conn:
            conn.execute(
                "UPDATE tasks SET download_progress = ?, updated_at = ? WHERE id = ?",
                (progress, _now(), task_id),
            )


def replace_segments(task_id: int, segments: list[dict]) -> None:
    with _db_lock:
        with _connect() as conn:
            conn.execute("DELETE FROM segments WHERE task_id = ?", (task_id,))
            conn.executemany(
                """
                INSERT INTO segments (task_id, start, end, text, confidence)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        task_id,
                        float(seg["start"]),
                        float(seg["end"]),
                        seg["text"],
                        seg.get("confidence"),
                    )
                    for seg in segments
                ],
            )


def reset_task(task_id: int) -> None:
    with _db_lock:
        with _connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?, error_msg = NULL, duration = NULL, lang = NULL, model = NULL, download_progress = NULL
                WHERE id = ?
                """,
                ("queued", _now(), task_id),
            )
            conn.execute("DELETE FROM segments WHERE task_id = ?", (task_id,))


def get_segments(task_id: int):
    with _db_lock:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT start, end, text FROM segments WHERE task_id = ? ORDER BY start",
                (task_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            if WHISPER_DEVICE == "auto":
                device = "cuda" if torch.cuda.is_available() else "cpu"
            elif WHISPER_DEVICE in {"cuda", "cpu"}:
                device = WHISPER_DEVICE
            else:
                device = "cpu"
            logger.info("whisper device: %s", device)
            _model = whisper.load_model(MODEL_NAME, device=device)
    return _model


def _download_file(url: str, dest: Path, task_id: int, max_attempts: int = 3) -> None:
    headers = {"User-Agent": "Mozilla/5.0"}
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            with requests.get(
                url,
                headers=headers,
                stream=True,
                timeout=(10, 60),
            ) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                last_report = -1.0
                last_time = 0.0
                if total > 0:
                    update_download_progress(task_id, 0.0)
                with open(dest, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
                            if total > 0:
                                downloaded += len(chunk)
                                percent = min(downloaded / total * 100.0, 100.0)
                                now = time.monotonic()
                                if percent - last_report >= 1.0 or now - last_time >= 1.0:
                                    update_download_progress(task_id, round(percent, 2))
                                    last_report = percent
                                    last_time = now
                if total > 0:
                    update_download_progress(task_id, 100.0)
            return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.warning("download attempt %s failed: %s", attempt, exc)
            if dest.exists():
                dest.unlink(missing_ok=True)
            time.sleep(2**attempt)
    raise last_exc


def _transcode_to_wav(source: Path, dest: Path) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(source),
    ]
    if MAX_DURATION_SECONDS > 0:
        cmd += ["-t", str(MAX_DURATION_SECONDS)]
    cmd += [
        "-ac",
        "1",
        "-ar",
        "16000",
        "-vn",
        str(dest),
    ]
    subprocess.run(
        cmd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _probe_duration(source: Path) -> Optional[float]:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(source),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        value = result.stdout.strip()
        if not value:
            return None
        return float(value)
    except Exception:  # noqa: BLE001
        return None


def _transcode_chunk_to_wav(source: Path, dest: Path, start: float, duration: float) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(start),
        "-t",
        str(duration),
        "-i",
        str(source),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-vn",
        str(dest),
    ]
    subprocess.run(
        cmd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _cleanup_dir(path: Path) -> None:
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def _process_task(task_id: int, url: str) -> None:
    tmp_dir = None
    try:
        logger.info("task %s: start", task_id)
        update_task(task_id, "downloading")
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"task_{task_id}_", dir=TMP_DIR))
        logger.info("task %s: downloading", task_id)

        parsed = urllib.parse.urlparse(url)
        ext = Path(parsed.path).suffix
        if not ext:
            ext = ".bin"
        download_path = tmp_dir / f"media{ext}"

        _download_file(url, download_path, task_id)

        update_task(task_id, "transcoding")
        logger.info("task %s: transcoding", task_id)

        duration = _probe_duration(download_path)
        if duration and MAX_DURATION_SECONDS > 0:
            duration = min(duration, MAX_DURATION_SECONDS)

        update_task(task_id, "transcribing")
        logger.info("task %s: transcribing", task_id)
        model = _get_model()
        use_fp16 = model.device.type == "cuda"
        segments = []

        if duration and CHUNK_SECONDS > 0:
            start = 0.0
            chunk_index = 0
            while start < duration:
                chunk_index += 1
                chunk_duration = min(CHUNK_SECONDS, duration - start)
                chunk_path = tmp_dir / f"chunk_{chunk_index:04d}.wav"
                _transcode_chunk_to_wav(download_path, chunk_path, start, chunk_duration)
                result = model.transcribe(
                    str(chunk_path),
                    language="zh",
                    fp16=use_fp16,
                    initial_prompt=INITIAL_PROMPT,
                )
                for seg in result.get("segments", []):
                    text = (seg.get("text") or "").strip()
                    if not text:
                        continue
                    seg_start = float(seg.get("start", 0.0)) + start
                    seg_end = float(seg.get("end", 0.0)) + start
                    segments.append(
                        {
                            "start": seg_start,
                            "end": seg_end,
                            "text": text,
                            "confidence": seg.get("avg_logprob"),
                        }
                    )
                chunk_path.unlink(missing_ok=True)
                start += chunk_duration
        else:
            audio_path = tmp_dir / "audio.wav"
            _transcode_to_wav(download_path, audio_path)
            result = model.transcribe(
                str(audio_path),
                language="zh",
                fp16=use_fp16,
                initial_prompt=INITIAL_PROMPT,
            )
            for seg in result.get("segments", []):
                text = (seg.get("text") or "").strip()
                if not text:
                    continue
                segments.append(
                    {
                        "start": seg.get("start", 0.0),
                        "end": seg.get("end", 0.0),
                        "text": text,
                        "confidence": seg.get("avg_logprob"),
                    }
                )

        replace_segments(task_id, segments)
        duration = None
        if segments:
            duration = float(segments[-1]["end"])
        update_task(
            task_id,
            "completed",
            error_msg=None,
            duration=duration,
            lang="zh",
            model=MODEL_NAME,
        )
        logger.info("task %s: completed (%s segments)", task_id, len(segments))
    except Exception as exc:  # noqa: BLE001
        logger.exception("task %s: failed", task_id)
        update_task(task_id, "failed", error_msg=str(exc))
    finally:
        if tmp_dir is not None:
            _cleanup_dir(tmp_dir)
        with _active_tasks_lock:
            _active_tasks.pop(task_id, None)


def start_task(task_id: int, url: str) -> None:
    with _active_tasks_lock:
        existing = _active_tasks.get(task_id)
        if existing and existing.is_alive():
            return
        thread = threading.Thread(target=_process_task, args=(task_id, url), daemon=True)
        _active_tasks[task_id] = thread

    thread.start()


def _is_audio_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    ext = Path(parsed.path).suffix.lower()
    return ext in {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}


def _format_ts(value: float) -> str:
    total = int(value)
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _urlencode(value: str) -> str:
    return urllib.parse.quote_plus(value)


templates.env.filters["ts"] = _format_ts
templates.env.filters["urlencode"] = _urlencode


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, url: Optional[str] = None, retry: int = 0):
    if not url:
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "url": None,
                "status": None,
                "status_label": None,
                "segments": [],
                "error_msg": None,
                "is_audio": False,
            },
        )

    url = url.strip()
    if not url:
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "url": None,
                "status": None,
                "status_label": None,
                "segments": [],
                "error_msg": None,
                "is_audio": False,
            },
        )

    url_hash = _hash_url(url)
    task = get_task_by_hash(url_hash)

    if task is None:
        task_id = create_task(url, url_hash)
        start_task(task_id, url)
        task = get_task_by_id(task_id)
    else:
        task_id = int(task["id"])
        if retry and task["status"] not in PROCESSING_STATUSES:
            reset_task(task_id)
            task = get_task_by_id(task_id)
            start_task(task_id, task["url"])
        elif task["status"] in PROCESSING_STATUSES:
            start_task(task_id, task["url"])

    segments = []
    if task["status"] == "completed":
        segments = get_segments(task_id)

    status_label = STATUS_LABELS.get(task["status"], task["status"])

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "url": task["url"],
            "status": task["status"],
            "status_label": status_label,
            "segments": segments,
            "error_msg": task["error_msg"],
            "download_progress": task["download_progress"],
            "is_audio": _is_audio_url(task["url"]),
        },
    )


@app.on_event("startup")
async def _startup() -> None:
    init_db()
