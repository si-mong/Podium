"""세션 라이프사이클 라우터.

흐름:
  POST /projects/{project_id}/sessions/start    -> 빈 세션 생성
  POST /sessions/{id}/chunks?chunk_index=N      -> 30초 webm 청크 업로드 (반복)
  POST /sessions/{id}/video/upload-url          -> 원본 영상 올릴 곳 (S3 presigned PUT, 또는 mode=local)
  POST /sessions/{id}/video/complete            -> S3 에 직접 올린 원본 영상 확인·등록
  POST /sessions/{id}/video                     -> 전체 연속 webm 업로드 (Stop 시 1회)
                                                   또는 "영상 업로드하기"로 고른 파일 (청크 없이 이것만)
                                                   STORAGE_BACKEND=local 일 때 쓰는 경로 (s3 여도 받아서 S3 로 올림)
  POST /sessions/{id}/end                       -> 오디오 추출 + concat (전처리만 완료)
                                                   청크가 없으면(업로드 영상) 전체 영상에서 바로 오디오 추출
  POST /sessions/{id}/analyze/motion            -> STEP 2 VLM 동작 분석 (별도 호출)
  POST /sessions/{id}/analyze/voice             -> STEP 3 음성 분석 (별도 호출)
  POST /sessions/{id}/analyze/segments          -> STEP 4 구간 분리 + 집계
  POST /sessions/{id}/analyze/motion-by-segment -> STEP 2 구간 기준 VLM 동작 분석 (segments 다음에 호출,
                                                   /analyze/motion 을 대체)
  GET    /sessions/{id}/voice-summary           -> 세션 전체 음성 지표 (필러/반복/무음/말속도)
  GET    /sessions/{id}/script                  -> 인터랙티브 스크립트용 문장 + 무음/필러/반복 (시각 포함)
  GET    /sessions/{id}/video                   -> 영상 스트리밍 (Range 지원, S3 면 presigned 주소로 302)
  POST   /sessions/{id}/video/ticket            -> <video> 태그용 단기 재생 티켓
  GET    /projects/{project_id}/sessions        -> 프로젝트의 세션(회차) 목록
  GET    /sessions/{id}                         -> 메타 + 청크 목록
  DELETE /sessions/{id}                         -> 세션 (DB + 파일) 삭제
"""
from __future__ import annotations

import logging
import mimetypes
import re
import time
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from app.api._deps import (
    get_current_user_id,
    get_owned_project,
    get_owned_session,
)
from app.core.database import get_db
from app.core.security import ACCESS_TYPE, VIDEO_TYPE, create_video_ticket, decode_token
from app.models import (
    Chunk, Feedback, Segment, SegmentAnalysis, Session, SessionSummary,
    SttSentence, VideoAnalysis, VoiceRaw,
)
from app.pipeline.step1_preprocess import FFmpegError, concat_audio, extract_chunk_audio, probe_duration, rotate_video
from app.schemas.session import (
    VideoTicket,
    MotionAnalysisResult,
    PreprocessResult,
    SessionDetail,
    SessionRead,
    SegmentationResult,
    SegmentItem,
    SegmentTrendPoint,
    ScriptResult,
    SegmentTrendResult,
    UploadResult,
    VideoUploadComplete,
    VideoUploadUrl,
    VideoUploadUrlRequest,
    VoiceAnalysisResult,
    VoiceSummary,
)
from app.services import object_store, storage, streaming
from app.services.analysis_log import tracked

logger = logging.getLogger(__name__)


def _settings():
    from app.core.config import settings
    return settings


# 실행 기록(analysis_events)에 남길 단계별 모델 이름. 파이프라인 모듈은 무거워서 실행 시점에 읽는다.
def _step2_model():
    from app.pipeline import step2_video_analysis
    return step2_video_analysis.MODEL


def _step4_model():
    from app.pipeline import step4_segmentation
    return step4_segmentation.MODEL


def _step5_model():
    from app.pipeline import step5_feedback
    return step5_feedback.MODEL


CHUNK_DURATION_SEC = 30
# "영상 업로드하기"로 받을 수 있는 확장자
ALLOWED_VIDEO_SUFFIXES = {".webm", ".mp4", ".mov"}


router = APIRouter(tags=["sessions"])


# ---------------------------------------------------------------------------
# 생성
# ---------------------------------------------------------------------------

@router.post(
    "/projects/{project_id}/sessions/start",
    response_model=SessionRead,
    status_code=201,
)
def start_session(
    project_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    get_owned_project(db, project_id, user_id)

    # 회차 번호 = 이 프로젝트에서 가장 큰 번호 + 1. (중간 회차를 지워도 다른 회차 번호는 그대로 유지된다.)
    next_no = db.scalar(
        select(func.coalesce(func.max(Session.session_no), 0) + 1).where(Session.project_id == project_id)
    )
    session = Session(project_id=project_id, session_no=next_no, status="recording")
    db.add(session)
    db.commit()
    db.refresh(session)

    storage.init_session_dirs(session.session_id)
    return session


# ---------------------------------------------------------------------------
# 업로드
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/chunks", response_model=UploadResult)
async def upload_chunk(
    session_id: int,
    chunk_index: int,
    file: UploadFile = File(...),
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    session = get_owned_session(db, session_id, user_id)

    path = storage.chunk_path(session_id, chunk_index)
    data = await file.read()
    size = storage.write_bytes(path, data)

    # 같은 chunk_index 재업로드(네트워크 재시도 등) 시 기존 행 갱신.
    existing = db.scalar(
        select(Chunk).where(
            Chunk.session_id == session_id, Chunk.chunk_index == chunk_index
        )
    )
    rel_path = str(path.relative_to(_settings_upload_dir()))
    if existing is None:
        db.add(Chunk(
            session_id=session_id,
            chunk_index=chunk_index,
            file_path=rel_path,
            t_start=chunk_index * CHUNK_DURATION_SEC,
            t_end=(chunk_index + 1) * CHUNK_DURATION_SEC,
        ))
    else:
        existing.file_path = rel_path
    db.commit()

    return UploadResult(size_bytes=size)


@router.post("/sessions/{session_id}/video", response_model=UploadResult)
async def upload_full_video(
    session_id: int,
    file: UploadFile = File(...),
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """전체 영상 저장. 실시간 촬영(full_video.webm)과 "영상 업로드하기"로 올린 파일 둘 다 여기로 온다.

    업로드 파일은 원본 확장자 그대로 저장한다 (변환하지 않음 — ffmpeg/opencv 가 mp4·mov 도 읽는다).
    """
    session = get_owned_session(db, session_id, user_id)
    suffix = _video_suffix(file.filename)

    # 메모리에 통째로 올리지 않고 디스크에 조금씩 쓴다 (예전엔 await file.read() 로 영상 전체를 RAM 에 올렸다).
    path = storage.full_video_path(session_id, suffix)
    size = storage.save_upload(path, file.file)
    if size > _settings().max_video_bytes:
        path.unlink(missing_ok=True)
        raise HTTPException(400, _too_large_message())

    # S3 모드인데 예전 프론트가 이 경로로 보낸 경우: 받은 파일을 S3 에 올린다. 로컬 파일은 분석용 사본으로 남긴다.
    if object_store.enabled():
        key = object_store.video_key(session_id, suffix)
        object_store.upload_file(path, key)
        new_stored = object_store.S3_PREFIX + key
    else:
        new_stored = str(path.relative_to(_settings_upload_dir()))

    _drop_old_video(session_id, session.full_video_path, new_stored)
    session.full_video_path = new_stored
    db.commit()

    return UploadResult(size_bytes=size)


@router.post("/sessions/{session_id}/video/upload-url", response_model=VideoUploadUrl)
def create_video_upload_url(
    session_id: int,
    body: VideoUploadUrlRequest,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """원본 영상을 올릴 곳을 알려준다.

    STORAGE_BACKEND=s3 : 이 세션 경로(sessions/<id>/full_video.*)에만, 정해진 시간 동안 쓸 수 있는
                         presigned PUT 주소를 준다. 브라우저는 영상을 API 서버를 거치지 않고 S3 에 바로 올린 뒤
                         POST /video/complete 를 부른다.
    STORAGE_BACKEND=local : mode="local" 만 돌려준다. 프론트는 예전처럼 POST /video 로 보낸다.
    """
    get_owned_session(db, session_id, user_id)
    suffix = _video_suffix(body.filename)
    if body.size_bytes is not None and body.size_bytes > _settings().max_video_bytes:
        raise HTTPException(400, _too_large_message())

    if not object_store.enabled():
        return VideoUploadUrl(mode="local")

    key = object_store.video_key(session_id, suffix)
    url, headers = object_store.presign_put(key, suffix)
    return VideoUploadUrl(mode="s3", url=url, key=key, headers=headers,
                          expires_in=_settings().s3_upload_url_expire_sec)


@router.post("/sessions/{session_id}/video/complete", response_model=UploadResult)
def complete_video_upload(
    session_id: int,
    body: VideoUploadComplete,
    background: BackgroundTasks,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """브라우저가 S3 에 다 올렸다고 알리면, S3 에 실제로 있는지 확인하고 세션에 등록한다.

    키는 이 세션의 원본 영상 키만 받는다 — 다른 세션의 키로 등록해 남의 영상을 가로채지 못하게.
    등록한 뒤 분석에 쓸 사본을 백그라운드에서 미리 받아 둔다 (분석 시작 때 기다리는 시간을 줄이려고).
    """
    session = get_owned_session(db, session_id, user_id)
    if not object_store.enabled():
        raise HTTPException(400, "S3 저장을 쓰지 않는 서버예요. POST /sessions/{id}/video 로 올려주세요.")
    if not re.fullmatch(rf"sessions/{session_id}/full_video\.(webm|mp4|mov)", body.key):
        raise HTTPException(400, "이 세션의 영상 키가 아니에요.")

    size = object_store.head_size(body.key)
    if size is None:
        raise HTTPException(400, "영상이 아직 올라가지 않았어요. 다시 시도해주세요.")
    if size > _settings().max_video_bytes:
        object_store.delete_key(body.key)
        raise HTTPException(400, _too_large_message())

    new_stored = object_store.S3_PREFIX + body.key
    # 같은 키로 다시 올렸을 수 있으니 예전 분석용 사본은 지운다.
    cache = storage.session_dir(session_id) / Path(body.key).name
    cache.unlink(missing_ok=True)
    _drop_old_video(session_id, session.full_video_path, new_stored)
    session.full_video_path = new_stored
    db.commit()

    background.add_task(object_store.prefetch, body.key, cache)
    return UploadResult(size_bytes=size)


def _video_suffix(filename: str | None) -> str:
    suffix = Path(filename or "").suffix.lower() or ".webm"
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        raise HTTPException(400, f"지원하지 않는 영상 형식이에요 ({suffix}). mp4, mov, webm 파일만 올릴 수 있어요.")
    return suffix


def _too_large_message() -> str:
    gb = _settings().max_video_bytes / 1024 ** 3
    return f"영상이 너무 커요. {gb:g}GB 이하로 올려주세요."


def _drop_old_video(session_id: int, old: str | None, new: str) -> None:
    """원본 영상을 다른 이름으로 바꿔 등록할 때(예: webm → mp4) 예전 파일·객체를 지운다."""
    if not old or old == new:
        return
    if object_store.is_s3_path(old):
        key = object_store.key_of(old)
        (storage.session_dir(session_id) / Path(key).name).unlink(missing_ok=True)
        try:
            object_store.delete_key(key)
        except Exception:  # noqa: BLE001
            logger.warning("예전 S3 영상을 지우지 못했습니다: %s", key, exc_info=True)
    else:
        (_settings_upload_dir() / old).unlink(missing_ok=True)


def _local_video_or_400(session_id: int, stored: str) -> tuple[Path, float]:
    try:
        path, download_sec = storage.local_video(session_id, stored)
    except FileNotFoundError:
        raise HTTPException(400, f"full_video file missing: {stored}")
    if not path.exists():
        raise HTTPException(400, f"full_video file missing: {stored}")
    return path, download_sec


@router.post("/sessions/{session_id}/video/rotate", response_model=UploadResult)
def rotate_full_video(
    session_id: int,
    quarter: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """전체 영상을 시계 방향 90°×quarter(1~3) 만큼 돌려 full_video.mp4 로 바꾼다.

    휴대폰을 가로로 들었는데 화면 방향 고정 때문에 페이지가 세로로 남으면, 휴대폰이 세로 영상을
    보내서 사람이 옆으로 누운 채 녹화된다. 촬영 화면은 촬영 후 "분석 시작" 전에 방향을 확인받고,
    돌려야 하면 동작 분석(STEP 2) 전에 이걸 부른다. 소리만 쓰는 전처리·음성 분석은 영향 없다.
    다시 인코딩하므로 영상 길이에 비례해 시간이 걸린다.
    """
    session = get_owned_session(db, session_id, user_id)
    if quarter not in (1, 2, 3):
        raise HTTPException(400, "quarter 는 1, 2, 3 중 하나여야 해요.")
    if not session.full_video_path:
        raise HTTPException(400, "전체 영상이 아직 저장되지 않았어요.")

    upload_dir = _settings_upload_dir()
    old = session.full_video_path
    src, _ = _local_video_or_400(session_id, old)
    dst = storage.full_video_path(session_id, ".mp4")
    tmp = dst.with_name("full_video_rotating.mp4")
    try:
        rotate_video(src, tmp, quarter)
    except FFmpegError as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(500, f"영상 방향을 바꾸지 못했어요: {exc}")
    tmp.replace(dst)
    if src.resolve() != dst.resolve():
        src.unlink(missing_ok=True)

    if object_store.is_s3_path(old):
        # 돌린 영상을 S3 원본으로 올린다. 로컬의 dst 는 분석용 사본으로 그대로 쓴다.
        key = object_store.video_key(session_id, ".mp4")
        object_store.upload_file(dst, key)
        new_stored = object_store.S3_PREFIX + key
        if object_store.key_of(old) != key:
            try:
                object_store.delete_key(object_store.key_of(old))
            except Exception:  # noqa: BLE001
                logger.warning("회전 전 S3 영상을 지우지 못했습니다: %s", old, exc_info=True)
    else:
        new_stored = str(dst.relative_to(upload_dir))

    session.full_video_path = new_stored
    db.commit()
    return UploadResult(size_bytes=dst.stat().st_size)


# ---------------------------------------------------------------------------
# 재생 (스트리밍)
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/video/ticket", response_model=VideoTicket)
def create_video_ticket_route(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """`<video>` 태그에 붙일 단기 재생 티켓을 발급한다.

    `<video src="...">` 는 브라우저가 직접 요청하므로 Authorization 헤더를 실을 수 없다.
    그래서 **이 세션 영상에만, 30분간** 유효한 별도 토큰을 발급해 쿼리스트링으로 넘긴다.
    (access 토큰을 URL 에 실으면 안 되는 이유는 app/core/security.py 주석 참고)

    티켓 발급 자체는 일반 인증이 필요하므로, 남의 세션 티켓은 애초에 못 받는다.
    """
    get_owned_session(db, session_id, user_id)   # 소유권 확인이 곧 발급 조건
    ticket, expires_in = create_video_ticket(user_id, session_id)
    return VideoTicket(ticket=ticket, expires_in=expires_in)


@router.get("/sessions/{session_id}/video")
def stream_video(
    session_id: int,
    request: Request,
    ticket: str | None = None,
    download: bool = False,
    db: DbSession = Depends(get_db),
):
    """녹화 원본(full_video.webm)을 Range 지원으로 내려준다 — 구간 재생용.

    `?download=1` 이면 "파일로 저장" 응답(Content-Disposition: attachment)으로 통째로 준다.
    파일 이름은 "폴더이름_N회차.확장자". 대시보드의 "영상 다운로드" 버튼이 쓴다.

    인증은 **둘 중 하나**를 받는다:
      - `Authorization: Bearer <access_token>`  (fetch/XHR 로 받을 때)
      - `?ticket=<video_ticket>`                (`<video src>` 로 직접 걸 때)

    ★ 파일 경로는 **DB 의 session.full_video_path 로만** 조립한다. 클라이언트가 보낸
      경로 문자열을 절대 쓰지 않는다 — 그러면 남의 영상이 그대로 새어나간다.
      세션 응답에 노출되는 `file_path` 는 표시용일 뿐 입력으로 쓰라는 값이 아니다.
    """
    user_id = _authorize_playback(request, ticket, session_id, db)
    session = get_owned_session(db, session_id, user_id)

    if not session.full_video_path:
        raise HTTPException(404, "업로드된 영상이 없습니다.")

    # S3 원본: 권한 확인은 여기서 끝났으니, 짧게 유효한 S3 주소로 넘긴다. 이후 Range 요청은 S3 가 처리한다.
    # 키는 DB 값으로만 정하므로 아래 로컬 경로와 같은 원칙(클라이언트 입력을 쓰지 않음)을 지킨다.
    if object_store.is_s3_path(session.full_video_path):
        key = object_store.key_of(session.full_video_path)
        name = _download_name(session, Path(key).suffix) if download else None
        return RedirectResponse(object_store.presign_get(key, name), status_code=302,
                                headers={"Cache-Control": "private, no-store"})

    upload_dir = _settings_upload_dir().resolve()
    path = (upload_dir / session.full_video_path).resolve()
    # DB 값이 어떤 경로로든 오염됐을 때를 대비한 이중 방어 — uploads/ 밖은 절대 안 준다.
    if not path.is_relative_to(upload_dir) or not path.is_file():
        raise HTTPException(404, "영상 파일을 찾을 수 없습니다.")

    # 촬영본은 webm, "영상 업로드하기"로 올린 파일은 mp4 등이라 확장자로 정한다.
    media_type = mimetypes.guess_type(path.name)[0] or "video/webm"
    if download:
        return FileResponse(path, media_type=media_type, filename=_download_name(session, path.suffix),
                            headers={"Cache-Control": "private, no-store"})
    return streaming.range_response(path, request, media_type=media_type)


def _download_name(session: Session, suffix: str) -> str:
    """다운로드 파일 이름 "폴더이름_N회차.확장자".
    파일 이름에 못 쓰는 글자는 _ 로 바꾼다 (한글은 그대로 — 응답에서 filename* 로 인코딩됨)."""
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", session.project.title).strip() or "podium"
    return f"{title}_{session.session_no}회차{suffix}"


def _authorize_playback(
    request: Request, ticket: str | None, session_id: int, db: DbSession
) -> int:
    """재생 요청 인증 — Bearer 헤더 우선, 없으면 티켓."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        payload = decode_token(auth[7:].strip(), ACCESS_TYPE)
        if payload is not None:
            return int(payload["sub"])

    if ticket:
        payload = decode_token(ticket, VIDEO_TYPE)
        # 티켓은 발급받은 그 세션에만 쓸 수 있다. 이 검사가 없으면 티켓 하나로
        # 다른 세션 영상까지 열린다.
        if payload is not None and payload.get("sid") == session_id:
            return int(payload["sub"])

    raise HTTPException(
        401,
        "인증이 필요합니다. Authorization 헤더 또는 ?ticket= 을 붙이세요.",
        headers={"WWW-Authenticate": "Bearer"},
    )


# ---------------------------------------------------------------------------
# 전처리 종료 (오디오 추출 + concat)
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/end", response_model=PreprocessResult)
@tracked("preprocess", model=lambda: "ffmpeg")
def end_session(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    session = get_owned_session(db, session_id, user_id)

    chunks = db.scalars(
        select(Chunk).where(Chunk.session_id == session_id).order_by(Chunk.chunk_index)
    ).all()
    upload_dir = _settings_upload_dir()
    full_audio = storage.full_audio_path(session_id)

    # 업로드한 영상: 30초 청크 없이 전체 영상 하나만 있다 → 거기서 바로 오디오를 뽑는다.
    if not chunks:
        if not session.full_video_path:
            raise HTTPException(400, "no chunks or video uploaded")
        video, download_sec = _local_video_or_400(session_id, session.full_video_path)
        try:
            extract_chunk_audio(video, full_audio)
        except FFmpegError:
            raise HTTPException(400, "영상에서 소리를 추출하지 못했어요. 소리가 있는 영상인지 확인해주세요.")
        session.status = "preprocessed"
        db.commit()
        return PreprocessResult(
            session_id=session_id,
            status=session.status,
            full_audio_path=str(full_audio.relative_to(upload_dir)),
            total_duration_sec=probe_duration(full_audio),
            chunk_count=0,
            timings={"download_sec": round(download_sec, 2)},
        )

    # 실시간 촬영: 30초 청크마다 오디오를 뽑아서 이어붙인다.
    wav_paths = []
    chunk_webm_paths = []
    for c in chunks:
        webm = upload_dir / c.file_path
        wav = storage.chunk_audio_path(session_id, c.chunk_index)
        extract_chunk_audio(webm, wav)
        wav_paths.append(wav)
        chunk_webm_paths.append(webm)

    concat_audio(wav_paths, full_audio)
    total_duration = probe_duration(full_audio)

    # STEP 2 VLM 호출은 분리된 라우터(/analyze/motion)에서 수행.
    # /end 는 전처리만 책임지므로 응답 시간 짧고 timeout 위험 없음.
    session.status = "preprocessed"
    db.commit()

    return PreprocessResult(
        session_id=session_id,
        status=session.status,
        full_audio_path=str(full_audio.relative_to(upload_dir)),
        total_duration_sec=total_duration,
        chunk_count=len(chunks),
    )


# ---------------------------------------------------------------------------
# STEP 2: VLM 동작 분석 (별도 호출, /end 이후)
# ---------------------------------------------------------------------------

def _to_video_timelines(timelines: dict | None, chunk_start: float) -> dict:
    """VLM 이 준 제스처 시각("MM:SS")을 전체 영상 기준 "M:SS" 로 바꾼다.

    Gemini 는 잘라낸 청크(20초~1분)만 보기 때문에 시각도 청크 시작을 0:00 으로 답한다.
    예) 1:30 에 시작하는 청크의 "00:17" → 실제로는 "1:47"
    """
    out = {}
    for key, times in (timelines or {}).items():
        converted = []
        for t in times or []:
            try:
                m, s = str(t).split(":")
                sec = int(chunk_start + int(m) * 60 + int(s))
            except ValueError:
                continue   # "MM:SS" 형식이 아니면 버린다
            converted.append(f"{sec // 60}:{sec % 60:02d}")
        out[key] = converted
    return out


@router.post(
    "/sessions/{session_id}/analyze/motion",
    response_model=MotionAnalysisResult,
)
@tracked("motion", model=_step2_model)
def analyze_motion(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """full_video 를 스마트 청킹한 뒤 VLM 동작 분석 → video_analyses 에 저장.

    /end (전처리) 이후 호출. 비싼 호출이라 idempotent하지 않음 — 호출당 Gemini 청구 발생.
    재호출 시 이 세션의 기존 video_analyses 행은 전부 지우고 새로 넣는다.

    업로드 청크(30초 고정)가 아니라 full_video 를 쓰는 이유: 스마트 청킹은 동작이
    시작되는 임의 시점부터 자르므로 30초 격자에 갇히면 안 된다.
    """
    session = get_owned_session(db, session_id, user_id)
    if session.status not in ("preprocessed", "analyzed"):
        raise HTTPException(400, f"session status must be preprocessed (got {session.status!r}); call /end first")

    upload_dir = _settings_upload_dir()

    if not session.full_video_path:
        raise HTTPException(400, "full_video not uploaded; POST /sessions/{id}/video first")
    video_path, download_sec = _local_video_or_400(session_id, session.full_video_path)

    # ffprobe 가 webm duration 을 못 읽는 경우가 흔해 full_audio 길이를 폴백으로 넘긴다.
    full_audio = storage.full_audio_path(session_id)
    duration_fallback = probe_duration(full_audio) if full_audio.exists() else None

    # lazy import — opencv / google-genai 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step2_chunking, step2_video_analysis

    t0 = time.perf_counter()
    plan, chunk_paths = step2_chunking.plan_and_extract(
        video_path=video_path,
        out_dir=storage.session_dir(session_id) / "vlm_chunks",
        duration_fallback=duration_fallback,
    )
    t1 = time.perf_counter()

    result = step2_video_analysis.run(
        session_id=session_id,
        chunk_paths=chunk_paths,
        output_dir=storage.session_dir(session_id),
    )
    timings = _motion_timings(download_sec, t1 - t0, time.perf_counter() - t1)

    # 재분석 시 이전 회차 행이 남지 않도록 통째로 교체.
    db.query(VideoAnalysis).filter(VideoAnalysis.session_id == session_id).delete()

    # plan[i] 와 vlm_items[i] 는 같은 청크 (run() 이 순서를 보장).
    vlm_items = result.get("VLM_segment_result", [])
    for chunk, item in zip(plan, vlm_items):
        db.add(VideoAnalysis(
            session_id=session_id,
            t_start=chunk.start_sec,
            t_end=chunk.end_sec,
            kind=chunk.kind,
            posture=item.get("posture"),
            eye_contact=item.get("eye_contact"),
            gesture=item.get("gesture"),
            gesture_counts=item.get("gesture_counts"),
            gesture_timelines=_to_video_timelines(item.get("gesture_timelines"), chunk.start_sec),
            notes=item.get("notes"),
        ))

    session.status = "analyzed"
    db.commit()
    storage.release_local_video(session_id, session.full_video_path)

    return MotionAnalysisResult(
        session_id=session_id,
        status=session.status,
        chunk_count=len(plan),
        analyzed_count=len(vlm_items),
        covered_sec=round(sum(c.duration_sec for c in plan), 2),
        json_output_path=str((storage.session_dir(session_id) / "vlm_analysis.json").relative_to(upload_dir)),
        timings=timings,
    )


def _motion_timings(download_sec: float, extract_sec: float, vlm_sec: float) -> dict:
    """동작 분석 세부 시간 — 관리자 화면 실행 기록(detail)에 남는다.
    download_sec: S3 에서 원본 받기 (로컬 원본·이미 받아 둔 사본이면 0) / extract_sec: ffmpeg 청크 자르기 / vlm_sec: Gemini"""
    return {"download_sec": round(download_sec, 2), "extract_sec": round(extract_sec, 2),
            "vlm_sec": round(vlm_sec, 2)}


# segment_analyses 중 영상에서 나오는 칸. segments 단계에선 영상 결과가 아직 없어 비어 있으므로
# motion-by-segment 가 VLM 분석 뒤에 채운다.
_VIDEO_AGG_KEYS = (
    "gesture_counts", "positive_gesture_count", "negative_gesture_count",
    "posture_counts", "eye_contact_counts", "motion_notes", "gesture_timelines",
)


@router.post(
    "/sessions/{session_id}/analyze/motion-by-segment",
    response_model=MotionAnalysisResult,
)
@tracked("motion", model=_step2_model)
def analyze_motion_by_segment(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """STEP 4 가 나눈 구간을 기준으로 영상을 잘라(청크 최대 1분) VLM 동작 분석 → video_analyses 에 저장.

    **/analyze/segments 다음에** 호출한다. (위의 /analyze/motion 은 스마트 청킹이라 구간과 상관없이
    잘랐고, 이 API 로 대체됨)

    분석이 끝나면 구간별 영상 집계(segment_analyses 의 제스처·자세·시선·motion_notes)도 채운다.
    segments 단계에선 영상 결과가 아직 없어 이 칸들이 비어 있기 때문. STEP 5 종합 피드백은
    motion_notes 를 동작·시선 근거로 쓰므로 꼭 채워야 한다.

    재호출 시 이 세션의 기존 video_analyses 행은 전부 지우고 새로 넣는다.
    """
    session = get_owned_session(db, session_id, user_id)

    seg_rows = db.execute(
        select(Segment, SegmentAnalysis)
        .join(SegmentAnalysis, SegmentAnalysis.segment_id == Segment.segment_id)
        .where(Segment.session_id == session_id)
        .order_by(Segment.t_start)
    ).all()
    if not seg_rows:
        raise HTTPException(
            400, "segments 가 없습니다. 먼저 POST /sessions/{id}/analyze/segments 를 호출하세요.")

    upload_dir = _settings_upload_dir()
    if not session.full_video_path:
        raise HTTPException(400, "full_video not uploaded; POST /sessions/{id}/video first")
    video_path, download_sec = _local_video_or_400(session_id, session.full_video_path)

    # lazy import — google-genai 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step2_segment_chunking, step2_video_analysis, step4_aggregate

    segments = [{"segment_id": seg.segment_id, "t_start": seg.t_start, "t_end": seg.t_end}
                for seg, _ in seg_rows]
    plan = step2_segment_chunking.plan_chunks(segments)
    t0 = time.perf_counter()
    chunk_paths = step2_segment_chunking.extract_chunks(
        video_path, plan, storage.session_dir(session_id) / "vlm_chunks")
    t1 = time.perf_counter()

    result = step2_video_analysis.run(
        session_id=session_id,
        chunk_paths=chunk_paths,
        output_dir=storage.session_dir(session_id),
    )
    timings = _motion_timings(download_sec, t1 - t0, time.perf_counter() - t1)

    # 재분석 시 이전 회차 행이 남지 않도록 통째로 교체.
    db.query(VideoAnalysis).filter(VideoAnalysis.session_id == session_id).delete()

    # plan[i] 와 vlm_items[i] 는 같은 청크 (run() 이 순서를 보장).
    vlm_items = result.get("VLM_segment_result", [])
    videos = []
    for chunk, item in zip(plan, vlm_items):
        video = {
            "t_start": chunk.start_sec,
            "t_end": chunk.end_sec,
            "posture": item.get("posture"),
            "eye_contact": item.get("eye_contact"),
            "gesture": item.get("gesture"),
            "gesture_counts": item.get("gesture_counts"),
            "gesture_timelines": _to_video_timelines(item.get("gesture_timelines"), chunk.start_sec),
            "notes": item.get("notes"),
        }
        db.add(VideoAnalysis(session_id=session_id, kind="segment", **video))
        videos.append(video)

    # 구간별 영상 집계 채우기 — step4_aggregate.aggregate() 를 그대로 불러 쓴다.
    # 영상 칸만 가져다 쓰므로 문장·음성 자리엔 빈 값을 넘긴다 (음성 칸은 segments 단계 값 유지).
    for seg, sa in seg_rows:
        agg = step4_aggregate.aggregate(
            {"t_start": seg.t_start, "t_end": seg.t_end}, [], {}, videos)
        for key in _VIDEO_AGG_KEYS:
            setattr(sa, key, agg[key])

    # status 는 바꾸지 않는다 — segments 단계가 만든 "segmented" 를 그대로 둔다.
    db.commit()
    # 영상을 쓰는 마지막 단계라 S3 원본의 분석용 사본은 여기서 지운다 (재분석하면 다시 받는다).
    storage.release_local_video(session_id, session.full_video_path)

    return MotionAnalysisResult(
        session_id=session_id,
        status=session.status,
        chunk_count=len(plan),
        analyzed_count=len(vlm_items),
        covered_sec=round(sum(c.duration_sec for c in plan), 2),
        json_output_path=str((storage.session_dir(session_id) / "vlm_analysis.json").relative_to(upload_dir)),
        timings=timings,
    )


# ---------------------------------------------------------------------------
# VLM 분석 결과 조회
# ---------------------------------------------------------------------------

@router.get("/sessions/{session_id}/analysis")
def get_session_analysis(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """세션의 영상분석 결과를 시간 순으로 반환."""
    session = get_owned_session(db, session_id, user_id)

    rows = db.scalars(
        select(VideoAnalysis)
        .where(VideoAnalysis.session_id == session_id)
        .order_by(VideoAnalysis.t_start)
    ).all()

    return {
        "session_id": session_id,
        "status": session.status,
        "analyses": [
            {
                "t_start": r.t_start,
                "t_end": r.t_end,
                "kind": r.kind,
                "posture": r.posture,
                "eye_contact": r.eye_contact,
                "gesture": r.gesture,
                "notes": r.notes,
                "gesture_counts": r.gesture_counts,
            }
            for r in rows
        ],
    }


# ---------------------------------------------------------------------------
# 음성 분석 요약 조회
# ---------------------------------------------------------------------------

@router.get("/sessions/{session_id}/voice-summary", response_model=VoiceSummary)
def get_voice_summary(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """세션 전체 음성 지표를 한 번에 반환 (단일 분석 화면 상단 카드용).

    필러/반복/무음은 STEP 3 결과(voice_raws), 말하기 속도는 STEP 4 결과(session_summaries)에서
    가져온다. 해당 단계가 아직 안 끝났으면 그 값만 None 으로 나간다.
    """
    get_owned_session(db, session_id, user_id)

    voice_raw = db.get(VoiceRaw, session_id)
    summary = db.get(SessionSummary, session_id)

    filler_count = repetition_count = silence_ratio = None
    if voice_raw is not None:
        filler_count = len(voice_raw.filler_words or [])
        repetition_count = len(voice_raw.repetitions or [])
        if voice_raw.total_duration > 0:
            silence_sec = sum(s["duration"] for s in (voice_raw.silence_segments or []))
            silence_ratio = round(silence_sec / voice_raw.total_duration, 3)

    return VoiceSummary(
        session_id=session_id,
        filler_count=filler_count,
        repetition_count=repetition_count,
        silence_ratio=silence_ratio,
        avg_speaking_rate_spm=summary.avg_speaking_rate_spm if summary else None,
    )


@router.get("/sessions/{session_id}/script", response_model=ScriptResult)
def get_script(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """인터랙티브 스크립트용 데이터 — 문장(stt_sentences)과 그 위에 얹을 무음/필러/반복(voice_raws).

    STEP 3 가 안 끝난 세션은 전부 빈 배열로 나간다.
    """
    get_owned_session(db, session_id, user_id)

    sentences = db.scalars(
        select(SttSentence).where(SttSentence.session_id == session_id).order_by(SttSentence.t_start)
    ).all()
    voice_raw = db.get(VoiceRaw, session_id)

    return ScriptResult(
        session_id=session_id,
        sentences=[{"t_start": s.t_start, "t_end": s.t_end, "text": s.text} for s in sentences],
        silences=(voice_raw.silence_segments or []) if voice_raw else [],
        fillers=(voice_raw.filler_words or []) if voice_raw else [],
        repetitions=(voice_raw.repetitions or []) if voice_raw else [],
    )


# ---------------------------------------------------------------------------
# 조회 / 삭제
# ---------------------------------------------------------------------------

@router.get("/projects/{project_id}/sessions", response_model=list[SessionRead])
def list_sessions(
    project_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """프로젝트의 세션(연습 회차) 목록을 최신순으로 반환.

    목록이므로 청크는 내리지 않는다 — 회차당 수십 개라 응답이 불필요하게 커진다.
    청크까지 필요하면 GET /sessions/{id}.
    """
    get_owned_project(db, project_id, user_id)

    return db.scalars(
        select(Session)
        .where(Session.project_id == project_id)
        .order_by(Session.created_at.desc())
    ).all()


@router.get("/sessions/{session_id}", response_model=SessionDetail)
def get_session(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    return get_owned_session(db, session_id, user_id, with_chunks=True)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    session = get_owned_session(db, session_id, user_id)
    db.delete(session)  # cascade로 chunks/segments/... 자동 삭제
    db.commit()
    storage.delete_session_files(session_id)


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------

def _settings_upload_dir():
    # config의 upload_dir이 Path임을 보장. 매 호출 가져와 테스트 시 패치 쉬움.
    from app.core.config import settings
    return settings.upload_dir


# ---------------------------------------------------------------------------
# STEP 3 — 음성 분석
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/analyze/voice", response_model=VoiceAnalysisResult)
@tracked("voice", model=lambda: _settings().whisper_model)
def analyze_voice(
    session_id: int,
    keywords: str = "",
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """full_audio 로 STT + 무음 + 필러 + 반복 + 발화속도 → voice_raws / stt_sentences 저장.

    /end (전처리) 이후 호출. STEP 2(동작 분석)와 **서로 의존하지 않으므로** 순서 무관하며
    동시에 돌려도 된다. 10분 발표에 수 분이 걸려 /end 에 묶지 않고 분리했다.

    keywords: 발표 주제·고유명사를 쉼표로. hotwords 로 전달돼 해당 어휘 인식률이 오른다.
      **발표에 실제로 나오는 고유명사만** 넣을 것 — 무관한 단어는 디코딩을 흔든다.

    STT 모델은 고르지 못하고 항상 설정값(`settings.whisper_model`, 기본 SeloWhisper)을 쓴다.

    재호출 시 이 세션의 기존 voice_raws / stt_sentences 는 지우고 새로 넣는다.
    """
    session = get_owned_session(db, session_id, user_id)
    if session.status not in ("preprocessed", "analyzed"):
        raise HTTPException(
            400,
            f"session status must be preprocessed (got {session.status!r}); call /end first",
        )

    full_audio = storage.full_audio_path(session_id)
    if not full_audio.exists():
        raise HTTPException(400, "full_audio missing; call /end first")

    # lazy import — torch/transformers 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step3_voice_analysis

    result = step3_voice_analysis.run(full_audio, keywords=keywords)
    rows = step3_voice_analysis.to_db_rows(session_id, result)

    # 재분석 시 이전 회차 행이 남지 않도록 통째로 교체.
    db.query(SttSentence).filter(SttSentence.session_id == session_id).delete()
    db.query(VoiceRaw).filter(VoiceRaw.session_id == session_id).delete()

    db.add(VoiceRaw(**rows["voice_raw"]))
    for row in rows["stt_sentences"]:
        db.add(SttSentence(**row))

    session.status = "analyzed"
    db.commit()

    m = result["metrics"]
    timings = _voice_timings(result["diagnostics"])
    logger.info("STEP 3 세부 시간 (session=%s): %s", session_id, timings)
    return VoiceAnalysisResult(
        session_id=session_id,
        status=session.status,
        model=result["diagnostics"]["model_size"],
        total_duration=m["total_duration"],
        sentence_count=len(rows["stt_sentences"]),
        silence_count=m["silence_count"],
        filler_count=m["filler_count"],
        repetition_count=m["repetition_count"],
        speaking_rate_spm=m["speaking_rate_spm"],
        articulation_rate_spm=m["articulation_rate_spm"],
        elapsed_sec=round(timings["vad_sec"] + timings["stt_sec"] + timings["filler_sec"], 2),
        timings=timings,
    )


def _voice_timings(diag: dict) -> dict:
    """음성 분석 안의 세부 시간. analysis_events.detail 에 저장돼 관리자 화면에서 보인다.

    stt_sec = stt_wait_sec(업로드·GPU 대기·모델 로딩) + stt_decode_sec(실제 인식).
    Modal 이면 stt_wait_sec 를 다시 queue_sec(배정 대기+부팅)·model_load_sec 로 나눈다.
    """
    el = diag["elapsed"]
    remote = diag.get("stt_remote") or {}
    t = {
        "vad_sec": el.get("vad_sec", 0.0),
        "stt_sec": el.get("stt_sec", 0.0),
        "stt_wait_sec": el.get("stt_load_sec", 0.0),
        "stt_decode_sec": el.get("stt_decode_sec", 0.0),
        "filler_sec": el.get("filler_sec", 0.0),
    }
    for k in ("queue_sec", "model_load_sec", "gpu", "cold"):
        if remote.get(k) is not None:
            t[f"stt_{k}"] = remote[k]
    return t


# ---------------------------------------------------------------------------
# STEP 4 — 구간 분리 + 집계
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/analyze/segments", response_model=SegmentationResult)
@tracked("segments", model=_step4_model)
def analyze_segments(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """STT 문장을 의미 단위 구간으로 나누고, 구간별로 앞 단계 결과를 집계한다.

    **STEP 2(동작)와 STEP 3(음성)이 모두 끝난 뒤** 호출해야 한다. 둘 다 이 단계의
    입력이기 때문. STEP 3 는 필수(문장이 없으면 나눌 수 없음), STEP 2 는 선택 —
    없으면 동작 관련 컬럼만 비워둔다.

    LLM 에는 **문장 번호만** 넘기고 시각은 stt_sentences 에서 가져온다.
    (근거는 _refs/Dev-STEP4.md)

    재호출 시 이 세션의 기존 segments 는 통째로 교체된다 — segment_analyses 와
    feedbacks 는 FK CASCADE 로 함께 지워진다.
    """
    session = get_owned_session(db, session_id, user_id)

    sentences = db.scalars(
        select(SttSentence).where(SttSentence.session_id == session_id)
        .order_by(SttSentence.t_start)
    ).all()
    if not sentences:
        raise HTTPException(
            400, "stt_sentences 가 없습니다. 먼저 POST /sessions/{id}/analyze/voice 를 호출하세요.")

    sent_dicts = [{"text": s.text, "t_start": s.t_start, "t_end": s.t_end}
                  for s in sentences]

    voice_raw = db.get(VoiceRaw, session_id)
    vr = {
        "silence_segments": voice_raw.silence_segments if voice_raw else [],
        "filler_words": voice_raw.filler_words if voice_raw else [],
        "repetitions": voice_raw.repetitions if voice_raw else [],
    }
    videos = [
        {"t_start": v.t_start, "t_end": v.t_end, "posture": v.posture,
         "eye_contact": v.eye_contact, "gesture_counts": v.gesture_counts,
         "gesture_timelines": v.gesture_timelines, "notes": v.notes}
        for v in db.scalars(
            select(VideoAnalysis).where(VideoAnalysis.session_id == session_id)
        ).all()
    ]

    # lazy import — google-genai 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step4_aggregate, step4_segmentation

    total = voice_raw.total_duration if voice_raw else sent_dicts[-1]["t_end"]
    result = step4_segmentation.run(sent_dicts, total_duration=total)

    # 재분석 시 이전 회차가 남지 않도록 통째로 교체 (CASCADE 로 하위도 정리됨).
    db.query(Segment).filter(Segment.session_id == session_id).delete()
    db.flush()

    per_segment: list[dict] = []
    items: list[SegmentItem] = []
    for seg in result.segments:
        row = Segment(session_id=session_id, label=seg.label, title=seg.title,
                      t_start=seg.t_start, t_end=seg.t_end)
        db.add(row)
        db.flush()   # segment_id 확보

        agg = step4_aggregate.aggregate(
            {"t_start": seg.t_start, "t_end": seg.t_end},
            sent_dicts, vr, videos,
        )
        db.add(SegmentAnalysis(segment_id=row.segment_id, **agg))
        per_segment.append(agg)
        items.append(SegmentItem(
            segment_id=row.segment_id, label=seg.label, title=seg.title,
            t_start=seg.t_start, t_end=seg.t_end,
            duration=round(seg.t_end - seg.t_start, 3),
            silence_count=agg["silence_count"], filler_count=agg["filler_count"],
            repetition_count=agg["repetition_count"],
            speaking_rate_spm=agg["speaking_rate_spm"],
            articulation_rate_spm=agg["articulation_rate_spm"],
        ))

    # 세션 요약 — 1:1 이므로 기존 행을 지우고 새로 넣는다
    db.query(SessionSummary).filter(SessionSummary.session_id == session_id).delete()
    db.add(SessionSummary(session_id=session_id,
                          **step4_aggregate.summarize(per_segment, total)))

    session.status = "segmented"
    db.commit()

    return SegmentationResult(
        session_id=session_id, status=session.status,
        segment_count=len(items), sentence_count=len(sent_dicts),
        segments=items, warnings=result.warnings,
    )


# ---------------------------------------------------------------------------
# STEP 5 — 구간별 LLM 분석
# ---------------------------------------------------------------------------

def _load_feedback_inputs(db: DbSession, session_id: int):
    """구간별 LLM 분석에 보낼 세 데이터를 DB 에서 모은다.

    반환: (video_analysis, voice_timeline, segments_payload)
      segments_payload 는 구간 순서대로이며 segment_id 를 포함한다.
    """
    voice_raw = db.get(VoiceRaw, session_id)
    if not voice_raw:
        raise HTTPException(
            400, "voice_raws 가 없습니다. 먼저 POST /sessions/{id}/analyze/voice 를 호출하세요.")

    seg_rows = db.execute(
        select(Segment, SegmentAnalysis)
        .join(SegmentAnalysis, SegmentAnalysis.segment_id == Segment.segment_id)
        .where(Segment.session_id == session_id)
        .order_by(Segment.t_start)
    ).all()
    if not seg_rows:
        raise HTTPException(
            400, "segments 가 없습니다. 먼저 POST /sessions/{id}/analyze/segments 를 호출하세요.")

    video_analysis = [
        {"t_start": v.t_start, "t_end": v.t_end, "kind": v.kind,
         "posture": v.posture, "eye_contact": v.eye_contact, "gesture": v.gesture,
         "gesture_counts": v.gesture_counts, "gesture_timelines": v.gesture_timelines, "notes": v.notes}
        for v in db.scalars(
            select(VideoAnalysis).where(VideoAnalysis.session_id == session_id)
            .order_by(VideoAnalysis.t_start)
        ).all()
    ]

    voice_timeline = {
        "total_duration": voice_raw.total_duration,
        "silence_segments": voice_raw.silence_segments,
        "filler_words": voice_raw.filler_words,
        "repetitions": voice_raw.repetitions,
    }

    segments_payload = [
        {"segment_id": seg.segment_id, "label": seg.label, "title": seg.title,
         "t_start": seg.t_start, "t_end": seg.t_end,
         "stt_text": sa.stt_text, "filler_count": sa.filler_count,
         "repetition_count": sa.repetition_count, "speaking_rate_spm": sa.speaking_rate_spm,
         "silence_ratio": sa.silence_ratio, "positive_gesture_count": sa.positive_gesture_count,
         "negative_gesture_count": sa.negative_gesture_count,
         # STEP2 notes(이 구간과 겹치는 영상 조각들의 자세·동작·시선처리 서술)를 이어붙인 것 +
         # 그 조각들의 gesture_timelines 를 합친 것(STEP4 aggregate() 계산). 종합 피드백
         # (run_overall)은 원본 video_analysis 를 안 받으므로 이 두 필드가 유일한 동작·시선 근거.
         "motion_notes": sa.motion_notes, "gesture_timelines": sa.gesture_timelines}
        for seg, sa in seg_rows
    ]
    return video_analysis, voice_timeline, segments_payload


def _feedback_to_dict(fb: Feedback | None) -> dict | None:
    # 예전 방식(fb_* 텍스트)으로만 저장된 행은 새 형식이 없으므로 "없음"으로 본다
    if fb is None or (fb.strengths is None and fb.improvements is None):
        return None
    # rating 은 나중에 추가된 칸이라 예전에 분석한 구간은 None (화면에서 스티커를 안 그림)
    return {"rating": fb.rating, "strengths": fb.strengths or [], "improvements": fb.improvements or []}


@router.post("/sessions/{session_id}/analyze/segment-feedback")
@tracked("segment_feedback", model=_step5_model)
def analyze_segment_feedback(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """구간마다 GPT(gpt-4.1)를 따로 호출해 구간별 피드백을 받아 feedbacks 테이블에 저장한다.

    호출 수 = 구간 수 (동시에 최대 4개). 구간 하나에 발표 전체 목차 + 그 구간의 전사문·지표 +
    그 구간과 겹치는 영상 조각 + 그 구간에서 시작한 무음·필러·반복만 보낸다.
    일부 구간이 실패해도 성공한 구간은 저장하고, 실패한 구간은 응답의 error 에 적는다.
    재호출하면 성공한 구간의 기존 피드백은 새 결과로 바뀐다.
    """
    get_owned_session(db, session_id, user_id)
    video_analysis, voice_timeline, segments_payload = _load_feedback_inputs(db, session_id)

    # lazy import — google-genai 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step5_feedback

    results = step5_feedback.run_segments(segments_payload, video_analysis, voice_timeline)

    by_id = {s["segment_id"]: s for s in segments_payload}
    out = []
    for r in results:
        seg = by_id[r["segment_id"]]
        item = {"segment_id": seg["segment_id"], "label": seg["label"], "title": seg["title"],
                "t_start": seg["t_start"], "t_end": seg["t_end"]}
        if "feedback" in r:
            f = r["feedback"]
            row = db.get(Feedback, seg["segment_id"]) or Feedback(segment_id=seg["segment_id"])
            row.strengths = f.get("strengths") or []
            row.improvements = f.get("improvements") or []
            row.rating = f.get("rating")
            db.add(row)
            item["feedback"] = _feedback_to_dict(row)
        else:
            item["error"] = r["error"]
        out.append(item)
    db.commit()

    return {"session_id": session_id, "segments": out}


@router.get("/sessions/{session_id}/segment-feedback")
def get_segment_feedback(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """저장된 구간별 피드백 조회 (재실행 없이). 아직 없는 구간은 feedback: null."""
    get_owned_session(db, session_id, user_id)

    rows = db.execute(
        select(Segment, Feedback)
        .outerjoin(Feedback, Feedback.segment_id == Segment.segment_id)
        .where(Segment.session_id == session_id)
        .order_by(Segment.t_start)
    ).all()

    return {
        "session_id": session_id,
        "segments": [
            {"segment_id": seg.segment_id, "label": seg.label, "title": seg.title,
             "t_start": seg.t_start, "t_end": seg.t_end, "feedback": _feedback_to_dict(fb)}
            for seg, fb in rows
        ],
    }


@router.post("/sessions/{session_id}/analyze/overall-feedback")
@tracked("overall_feedback", model=_step5_model)
def analyze_overall_feedback(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """GPT 를 한 번만 호출해 발표 전체 총평(핵심 한 줄 + 3~4문장 부가 설명)을 받아
    session_summaries.llm_feedback 에 저장한다.

    STEP 4(POST /sessions/{id}/analyze/segments)가 먼저 끝나 있어야 한다.
    재호출하면 기존 총평은 새 결과로 바뀐다. session_summaries 행은 STEP 4가 이미 만들어뒀을
    수 있으니(총 길이·구간 수 등) 지우지 않고 llm_feedback 칸만 갱신한다.
    """
    get_owned_session(db, session_id, user_id)
    video_analysis, voice_timeline, segments_payload = _load_feedback_inputs(db, session_id)

    # lazy import — google-genai 미설치 환경에서도 API 서버는 정상 기동.
    from app.pipeline import step5_feedback

    # 구간 등급(잘함/보통/개선필요) — 구간별 피드백이 먼저 끝나 있으면 headline 비중을 정하는 데 쓴다
    ratings = []
    for s in segments_payload:
        fb = db.get(Feedback, s["segment_id"])
        ratings.append(fb.rating if fb else None)

    try:
        result = step5_feedback.run_overall(segments_payload, video_analysis, voice_timeline, ratings)
    except RuntimeError as exc:
        raise HTTPException(502, f"종합 피드백 생성 실패: {exc}")

    summary = db.get(SessionSummary, session_id) or SessionSummary(session_id=session_id)
    summary.llm_feedback = result
    db.add(summary)
    db.commit()

    return {"session_id": session_id, "headline": result.get("headline"),
            "overall_summary": result.get("overall_summary")}


@router.get("/sessions/{session_id}/overall-feedback")
def get_overall_feedback(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """저장된 종합 피드백 조회 (재실행 없이). 아직 없으면 overall_summary: null.

    headline(핵심 한 줄)은 2026-10-18에 추가돼서, 그 전에 분석한 세션은 headline: null.
    """
    get_owned_session(db, session_id, user_id)
    summary = db.get(SessionSummary, session_id)
    llm = (summary.llm_feedback or {}) if summary else {}
    return {"session_id": session_id, "headline": llm.get("headline"),
            "overall_summary": llm.get("overall_summary")}


@router.get("/sessions/{session_id}/segments/trend", response_model=SegmentTrendResult)
def get_segment_trend(
    session_id: int,
    db: DbSession = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    """STEP 5 꺾은선 그래프용 — 세션 하나의 구간별 지표를 t_start 순으로 반환.

    STEP 4(POST /sessions/{id}/analyze/segments)가 먼저 끝나 있어야 한다.
    """
    get_owned_session(db, session_id, user_id)

    rows = db.execute(
        select(Segment, SegmentAnalysis)
        .join(SegmentAnalysis, SegmentAnalysis.segment_id == Segment.segment_id)
        .where(Segment.session_id == session_id)
        .order_by(Segment.t_start)
    ).all()

    return SegmentTrendResult(
        session_id=session_id,
        points=[
            SegmentTrendPoint(
                segment_id=seg.segment_id, label=seg.label, title=seg.title,
                t_start=seg.t_start, t_end=seg.t_end,
                filler_count=sa.filler_count,
                repetition_count=sa.repetition_count,
                speaking_rate_spm=sa.speaking_rate_spm,
                silence_ratio=sa.silence_ratio,
                positive_gesture_count=sa.positive_gesture_count,
                negative_gesture_count=sa.negative_gesture_count,
            )
            for seg, sa in rows
        ],
    )
