"""세션별 파일 저장 경로/IO 헬퍼.

uploads/<session_id>/
  ├── chunks/chunk_NNN.webm       업로드 청크 (30초 고정, 전송 단위)
  ├── audio/chunk_NNN.wav         청크별 오디오 (STEP 1)
  ├── vlm_chunks/chunk_NNN.mp4    스마트 청킹 산출물 (STEP 2, 재분석 시 덮어씀)
  ├── full_video.webm             연속 녹화본 — 스마트 청킹의 입력 (업로드한 영상이면 full_video.mp4 등 원본 확장자)
  │                               STORAGE_BACKEND=s3 이면 원본은 S3 에 있고, 여기 있는 건 분석용 사본이다.
  ├── full_audio.wav              concat 결과 (STEP 1)
  └── vlm_analysis.json           VLM 원본 응답

원본 영상의 위치(로컬/S3)는 session.full_video_path 로 구분한다 — app/services/object_store.py 참고.

주의: `chunks/`(전송 단위)와 `vlm_chunks/`(영상분석 단위)는 서로 다른 개념이다.
자세한 층 분리는 docs/CLAUDE.md "청크의 세 가지 의미" 참고.
"""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from app.core.config import settings
from app.services import object_store

logger = logging.getLogger(__name__)


def session_dir(session_id: int) -> Path:
    return settings.upload_dir / str(session_id)


def init_session_dirs(session_id: int) -> Path:
    d = session_dir(session_id)
    (d / "chunks").mkdir(parents=True, exist_ok=True)
    (d / "audio").mkdir(parents=True, exist_ok=True)
    return d


def chunk_path(session_id: int, chunk_index: int) -> Path:
    return session_dir(session_id) / "chunks" / f"chunk_{chunk_index:03d}.webm"


def chunk_audio_path(session_id: int, chunk_index: int) -> Path:
    return session_dir(session_id) / "audio" / f"chunk_{chunk_index:03d}.wav"


def full_video_path(session_id: int, suffix: str = ".webm") -> Path:
    """실시간 촬영본은 .webm, 업로드한 파일은 원본 확장자(.mp4/.mov 등)를 그대로 쓴다."""
    return session_dir(session_id) / f"full_video{suffix}"


def full_audio_path(session_id: int) -> Path:
    return session_dir(session_id) / "full_audio.wav"


def local_video(session_id: int, stored: str) -> tuple[Path, float]:
    """분석·회전에 쓸 원본 영상의 로컬 경로와, S3 에서 받는 데 걸린 초.

    stored 는 session.full_video_path. 로컬 파일이면 그대로(0초), S3 객체면 세션 폴더로 받아 온다.
    """
    if object_store.is_s3_path(stored):
        key = object_store.key_of(stored)
        dest = session_dir(session_id) / Path(key).name
        return dest, object_store.download_to(key, dest)
    return settings.upload_dir / stored, 0.0


def release_local_video(session_id: int, stored: str | None) -> None:
    """S3 에 원본이 있는 세션의 분석용 사본과 VLM 청크를 지운다. 다시 필요하면 S3 에서 받는다.

    로컬 원본(STORAGE_BACKEND=local)은 하나뿐인 원본이라 지우지 않는다.
    """
    if not object_store.is_s3_path(stored):
        return
    d = session_dir(session_id)
    (d / Path(object_store.key_of(stored)).name).unlink(missing_ok=True)
    shutil.rmtree(d / "vlm_chunks", ignore_errors=True)


def save_upload(path: Path, src) -> int:
    """업로드 파일을 메모리에 통째로 올리지 않고 조금씩 디스크에 쓴다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as out:
        shutil.copyfileobj(src, out, length=1024 * 1024)
    return path.stat().st_size


def write_bytes(path: Path, data: bytes) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return len(data)


def delete_session_files(session_id: int) -> None:
    """세션 파일 폴더와 S3 에 있는 원본 영상을 지운다. 실패해도 예외를 던지지 않는다.

    호출 시점에는 DB 행이 이미 지워진 뒤다. Windows 는 다른 곳이 열어 둔 파일(예: 영상을 재생 중인
    브라우저 요청)을 못 지워서, 예외를 그대로 던지면 "DB 는 지워졌는데 삭제 실패(500)"로 보인다.
    그래서 잠깐 기다렸다 몇 번 다시 시도하고, 그래도 안 되면 경고만 남긴다. (세션이 이미 없어서
    남은 파일은 화면에 나오지 않는다.)
    """
    if object_store.configured():
        try:
            object_store.delete_session_objects(session_id)
        except Exception:  # noqa: BLE001
            logger.warning("세션 %s 의 S3 영상을 지우지 못했습니다", session_id, exc_info=True)

    d = session_dir(session_id)
    error = None
    for _ in range(3):
        if not d.exists():
            return
        try:
            shutil.rmtree(d)
            return
        except OSError as e:
            error = e
            time.sleep(0.5)
    logger.warning("세션 %s 파일 폴더를 지우지 못했습니다: %s", session_id, error)
