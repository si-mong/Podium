from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chunk_id: int
    chunk_index: int
    file_path: str
    t_start: float
    t_end: float


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: int
    project_id: int
    session_no: int          # 프로젝트 안에서의 회차 번호 ("N회차 연습"의 N). 앞 회차를 지워도 안 바뀐다.
    status: str
    full_video_path: Optional[str]
    pdf_path: Optional[str]
    created_at: datetime


class SessionDetail(SessionRead):
    chunks: List[ChunkRead] = []


class VideoTicket(BaseModel):
    """`<video>` 태그용 단기 재생 티켓.

    사용법: `<video src="/sessions/{id}/video?ticket={ticket}">`
    expires_in 초가 지나면 401 — 재생 시작 전에 새로 받을 것.
    """

    ticket: str
    expires_in: int


class UploadResult(BaseModel):
    ok: bool = True
    size_bytes: int


class VideoUploadUrlRequest(BaseModel):
    filename: str             # 확장자로 저장 형식을 정한다 (.webm/.mp4/.mov)
    size_bytes: Optional[int] = None


class VideoUploadUrl(BaseModel):
    """원본 영상을 어디로 올릴지.

    mode="s3"    : `url` 로 PUT (헤더 `headers` 그대로) → POST /video/complete {key}
    mode="local" : 지금처럼 POST /sessions/{id}/video 에 파일을 보낸다 (STORAGE_BACKEND=local)
    """
    mode: str
    url: Optional[str] = None
    key: Optional[str] = None
    headers: dict[str, str] = {}
    expires_in: Optional[int] = None


class VideoUploadComplete(BaseModel):
    key: str


class PreprocessResult(BaseModel):
    session_id: int
    status: str
    full_audio_path: str
    total_duration_sec: Optional[float]
    chunk_count: int
    timings: dict | None = None     # 세부 시간 (S3 에서 영상 받기 등)


class SegmentItem(BaseModel):
    segment_id: int
    label: str | None
    title: str
    t_start: float
    t_end: float
    duration: float
    silence_count: int | None
    filler_count: int | None
    repetition_count: int | None
    speaking_rate_spm: float | None
    articulation_rate_spm: float | None


class SegmentationResult(BaseModel):
    """STEP 4 구간 분리 + 구간별 집계 결과."""
    session_id: int
    status: str
    segment_count: int
    sentence_count: int
    segments: list[SegmentItem]
    warnings: list[str]      # LLM 출력 검증·보정 내역


class SegmentTrendPoint(BaseModel):
    """STEP 5 꺾은선 그래프 한 점 — 세션 하나 안의 구간(segment) 하나."""
    segment_id: int
    label: str | None
    title: str
    t_start: float
    t_end: float
    filler_count: int | None
    repetition_count: int | None
    speaking_rate_spm: float | None
    silence_ratio: float | None
    positive_gesture_count: int | None
    negative_gesture_count: int | None


class SegmentTrendResult(BaseModel):
    session_id: int
    points: list[SegmentTrendPoint]   # t_start 오름차순 (구간 순서)


class VoiceAnalysisResult(BaseModel):
    """STEP 3 음성분석 결과 요약. 상세 수치는 voice_raws / stt_sentences 에 저장됨."""
    session_id: int
    status: str
    model: str                      # 실제 사용한 STT 모델 (설정으로 교체 가능)
    total_duration: float
    sentence_count: int
    silence_count: int
    filler_count: int
    repetition_count: int
    speaking_rate_spm: float        # 무음 포함 — 전체 템포
    articulation_rate_spm: float    # 무음 제외 — 조음 속도
    elapsed_sec: float
    timings: dict | None = None     # 세부 시간 (무음 검출 / GPU 대기 / 인식 / 필러) — sessions._voice_timings


class ScriptSentence(BaseModel):
    t_start: float
    t_end: float
    text: str                        # 비유창성 태그가 제거된 평문


class ScriptSilence(BaseModel):
    t_start: float
    t_end: float
    duration: float


class ScriptFiller(BaseModel):
    t_start: float
    t_end: float
    text: str | None = None          # 인식된 어휘. 모델 태그면 "<um>" 꼴, 음향 검출이면 None
    source: str | None = None        # "lexical"(모델 태그/사전) | "acoustic"(음향 검출)


class ScriptRepetition(BaseModel):
    t_start: float
    t_end: float
    text: str | None = None          # 예: "제 제 제가"
    count: int | None = None         # 반복 횟수 (3 = 세 번)
    kind: str | None = None          # "exact"(같은 말) | "stem"(앞부분만, 신뢰도 낮음)


class ScriptResult(BaseModel):
    """인터랙티브 스크립트용 — 문장과, 그 위에 얹을 무음/필러/반복을 시각과 함께 반환."""
    session_id: int
    sentences: list[ScriptSentence]
    silences: list[ScriptSilence]
    fillers: list[ScriptFiller]
    repetitions: list[ScriptRepetition]


class VoiceSummary(BaseModel):
    """단일 분석 화면 상단 카드용 — 세션 전체 음성 지표. 아직 없는 값은 None."""
    session_id: int
    filler_count: int | None                # 필러 단어 횟수 (STEP 3)
    repetition_count: int | None            # 반복(말더듬) 횟수 (STEP 3)
    silence_ratio: float | None             # 전체 무음 비율 0~1 (STEP 3)
    avg_speaking_rate_spm: float | None     # 평균 말하기 속도, 음절/분 (STEP 4 후에 채워짐)


class MotionAnalysisResult(BaseModel):
    session_id: int
    status: str
    chunk_count: int      # 스마트 청킹이 만든 청크 수 (업로드 청크 수와 무관)
    analyzed_count: int
    covered_sec: float    # VLM 이 실제로 본 총 길이 — 절감률 확인용
    json_output_path: str
    timings: dict | None = None     # 세부 시간 (S3 받기 / 청크 자르기 / Gemini)
