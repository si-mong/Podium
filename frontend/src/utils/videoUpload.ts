// 원본 영상 올리기 — 촬영을 끝냈을 때와 "영상 업로드하기" 둘 다 이걸 쓴다.
//
// 서버가 S3 저장을 쓰면(STORAGE_BACKEND=s3):
//   ① POST /video/upload-url → 이 세션 경로에만 쓸 수 있는 S3 주소를 받는다
//   ② 그 주소로 영상을 바로 PUT 한다 (API 서버를 거치지 않음)
//   ③ POST /video/complete → 서버가 S3 에 실제로 올라갔는지 확인하고 세션에 등록한다
// 아니면(mode=local) 예전처럼 POST /video 에 파일을 보낸다.
import { apiFetch, errorMessage } from "./api";

type UploadTarget = { mode: "s3" | "local"; url?: string; key?: string; headers?: Record<string, string> };

export async function uploadVideo(sessionId: number, file: Blob, filename: string): Promise<void> {
  const target = await getUploadTarget(sessionId, file, filename);

  if (target.mode !== "s3" || !target.url || !target.key) {
    const fd = new FormData();
    fd.append("file", file, filename); // 백엔드가 파일 이름의 확장자로 저장 형식을 정한다
    const res = await apiFetch(`/sessions/${sessionId}/video`, { method: "POST", body: fd });
    if (!res.ok) throw new Error(await errorMessage(res, "영상을 올리지 못했어요."));
    return;
  }

  // apiFetch 가 아니라 fetch 를 쓴다. S3 주소에 로그인 토큰(Authorization)을 실으면 토큰이 새고 서명도 깨진다.
  // 헤더는 서버가 준 그대로 보내야 한다 (Content-Type 이 서명에 들어 있음).
  const put = await fetch(target.url, { method: "PUT", headers: target.headers, body: file });
  if (!put.ok) throw new Error(`영상을 올리지 못했어요. (저장소 응답 ${put.status})`);

  const done = await apiFetch(`/sessions/${sessionId}/video/complete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key: target.key }),
  });
  if (!done.ok) throw new Error(await errorMessage(done, "영상을 등록하지 못했어요."));
}

async function getUploadTarget(sessionId: number, file: Blob, filename: string): Promise<UploadTarget> {
  const res = await apiFetch(`/sessions/${sessionId}/video/upload-url`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename, size_bytes: file.size }),
  });
  // 이 기능이 없는 예전 서버면 예전 방식으로 올린다.
  if (res.status === 404 || res.status === 405) return { mode: "local" };
  if (!res.ok) throw new Error(await errorMessage(res, "영상을 올릴 준비를 하지 못했어요."));
  return res.json();
}
