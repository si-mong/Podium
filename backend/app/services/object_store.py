"""원본 영상의 S3 저장 (STORAGE_BACKEND=s3 일 때).

무엇을 S3 에 두나
  원본 영상(full_video.*)만 둔다. 다시 찍지 않으면 되살릴 수 없는 파일이라서다.
  청크·오디오·VLM 청크·분석 JSON 은 원본에서 다시 만들 수 있으므로 서버 디스크(upload_dir)에 둔다.

DB 의 session.full_video_path
  - 로컬 파일: upload_dir 기준 상대 경로        예) 12/full_video.webm
  - S3 객체  : "s3:" + 객체 키                 예) s3:sessions/12/full_video.webm
  S3 로 옮기기 전 세션은 로컬 경로 그대로라 두 형식이 섞여 있어도 읽을 수 있게 한다.

흐름
  업로드  : API 가 presigned PUT 주소를 주고 브라우저가 S3 에 직접 올린다 → /video/complete 로 확인
  재생    : GET /video 가 권한 확인 뒤 presigned GET 주소로 302 를 보낸다 (Range 요청은 S3 가 처리)
  분석    : ffmpeg·Gemini 는 로컬 파일이 필요하므로 서버 디스크로 한 번 받아 쓴다 (local_video)

자격 증명은 boto3 기본 순서를 따른다. EC2 에서는 인스턴스 역할(IAM role)을 쓰고 키를 두지 않는다.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from app.core.config import settings

logger = logging.getLogger(__name__)

S3_PREFIX = "s3:"
CONTENT_TYPES = {".webm": "video/webm", ".mp4": "video/mp4", ".mov": "video/quicktime"}


def enabled() -> bool:
    """새로 올리는 원본 영상을 S3 에 둘지."""
    return settings.storage_backend == "s3"


def configured() -> bool:
    """버킷이 지정돼 있는지. STORAGE_BACKEND 를 local 로 되돌려도 S3 에 남은 영상은 지울 수 있어야 한다."""
    return bool(settings.s3_bucket)


def is_s3_path(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(S3_PREFIX)


def key_of(stored: str) -> str:
    return stored[len(S3_PREFIX):]


def session_prefix(session_id: int) -> str:
    return f"sessions/{session_id}/"


def video_key(session_id: int, suffix: str) -> str:
    return f"{session_prefix(session_id)}full_video{suffix}"


def content_type(suffix: str) -> str:
    return CONTENT_TYPES.get(suffix.lower(), "application/octet-stream")


# ---------------------------------------------------------------------------
# 클라이언트
# ---------------------------------------------------------------------------

def _make_client(endpoint: str):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        region_name=settings.s3_region,
        endpoint_url=endpoint or None,
        # 서명 v4 + 가상 호스트 방식. MinIO 는 경로 방식만 되므로 엔드포인트를 지정하면 경로 방식.
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if endpoint else "virtual"},
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    )


@lru_cache(maxsize=1)
def _client():
    """이 서버가 S3 에 직접 요청할 때 (HEAD, 받기, 올리기, 지우기)."""
    return _make_client(settings.s3_endpoint_url)


@lru_cache(maxsize=1)
def _presign_client():
    """브라우저에 건넬 presigned URL 을 만들 때. 서명에 호스트가 들어가므로 브라우저가 접속할 주소로 만든다."""
    return _make_client(settings.s3_public_endpoint_url or settings.s3_endpoint_url)


# ---------------------------------------------------------------------------
# presigned URL
# ---------------------------------------------------------------------------

def presign_put(key: str, suffix: str) -> tuple[str, dict[str, str]]:
    """브라우저가 S3 에 직접 PUT 할 주소. 서명에 Content-Type 이 들어가므로 돌려준 헤더를 그대로 보내야 한다."""
    headers = {"Content-Type": content_type(suffix)}
    url = _presign_client().generate_presigned_url(
        "put_object",
        Params={"Bucket": settings.s3_bucket, "Key": key, "ContentType": headers["Content-Type"]},
        ExpiresIn=settings.s3_upload_url_expire_sec,
        HttpMethod="PUT",
    )
    return url, headers


def presign_get(key: str, download_name: str | None = None) -> str:
    """재생·다운로드용 주소. download_name 을 주면 "파일로 저장" 응답이 된다."""
    params = {
        "Bucket": settings.s3_bucket,
        "Key": key,
        "ResponseContentType": content_type(Path(key).suffix),
        "ResponseCacheControl": "private, no-store",
    }
    if download_name:
        # 한글 파일 이름은 filename* (RFC 5987) 로. filename 은 ASCII 대체 이름.
        ascii_name = download_name.encode("ascii", "replace").decode().replace("?", "_")
        params["ResponseContentDisposition"] = (
            f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(download_name)}"
        )
    return _presign_client().generate_presigned_url(
        "get_object", Params=params, ExpiresIn=settings.s3_play_url_expire_sec,
    )


# ---------------------------------------------------------------------------
# 객체 다루기
# ---------------------------------------------------------------------------

def head_size(key: str) -> int | None:
    """객체 크기. 없으면 None."""
    from botocore.exceptions import ClientError

    try:
        return int(_client().head_object(Bucket=settings.s3_bucket, Key=key)["ContentLength"])
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def upload_file(path: Path, key: str) -> None:
    _client().upload_file(
        str(path), settings.s3_bucket, key,
        ExtraArgs={"ContentType": content_type(path.suffix)},
    )


def delete_key(key: str) -> None:
    _client().delete_object(Bucket=settings.s3_bucket, Key=key)


def delete_session_objects(session_id: int) -> None:
    """세션 폴더(sessions/<id>/) 아래 객체를 모두 지운다."""
    client = _client()
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=session_prefix(session_id)):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs:
            client.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": objs, "Quiet": True})


# ---------------------------------------------------------------------------
# 분석용 로컬 사본
# ---------------------------------------------------------------------------

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def download_to(key: str, dest: Path) -> float:
    """S3 객체를 dest 로 받는다. 이미 같은 크기의 파일이 있으면 받지 않는다. 받는 데 걸린 초를 돌려준다.

    같은 영상을 동시에 받지 않도록 키마다 잠근다. 업로드 완료 직후 미리 받기(prefetch)와
    분석 단계가 겹치면, 분석 쪽은 미리 받기가 끝날 때까지 기다렸다가 받은 파일을 쓴다.
    임시 이름으로 받은 뒤 바꾸므로 중간에 실패해도 반쯤 받은 파일이 남지 않는다.
    """
    with _lock_for(key):
        size = head_size(key)
        if size is None:
            raise FileNotFoundError(f"S3 에 영상이 없습니다: {key}")
        if dest.is_file() and dest.stat().st_size == size:
            return 0.0
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
        t0 = time.perf_counter()
        try:
            _client().download_file(settings.s3_bucket, key, str(tmp))
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
        elapsed = time.perf_counter() - t0
        logger.info("S3 영상 받기 %s (%.1f MB, %.2f초)", key, size / 1e6, elapsed)
        return elapsed


def prefetch(key: str, dest: Path) -> None:
    """업로드 완료 직후 백그라운드에서 미리 받아 둔다. 실패해도 분석 단계에서 다시 받으므로 경고만 남긴다."""
    try:
        download_to(key, dest)
    except Exception:  # noqa: BLE001
        logger.warning("S3 영상 미리 받기 실패: %s", key, exc_info=True)
