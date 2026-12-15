<div align="center">

# Podium
2026 CBNU CapstoneDesign

### **발표 연습, AI와 함께 혼자서도 쉽게!**

발표 영상 하나로 음성·자세·시선·제스처까지<br/>
**구간별로 분석하고 회차마다 성장 추이를 보여주는** AI 발표 코치

<img src="./docs/images/banner.webp" alt="Podium — 혼자 하는 발표 연습, AI 코치와 함께. AI 발표 코칭 서비스 (소프트웨어학부 03-06 · 최은재, 홍진수 · 지도교수 홍신)" width="100%"/>

</div>

| 항목 | 주소 |
|---|---|
| 🌐 서비스 | **[podium-it.co.kr](https://podium-it.co.kr)** |
| 📄 API 명세 | [docs/Dev-API명세.md](./docs/Dev-API명세.md) |
| 🗄️ DB 설계 (ERD) | [docs/DB-erd.md](./docs/DB-erd.md) |
| 🛠️ 개발 가이드 | [docs/개발가이드.md](./docs/개발가이드.md) |

---

## 프로젝트 소개

### 배경

> "발표 연습은 했는데, 뭘 고쳐야 할지 모르겠어요."

발표는 누구나 하지만, 제대로 피드백받을 기회는 거의 없습니다.<br/>
혼자 영상을 다시 봐도 **무엇이 문제인지** 짚어내기 어렵고, 매번 누군가에게 부탁할 수도 없습니다.

### 목표

**Podium은 그 자리를 대신합니다.**<br/>
영상 한 편을 업로드하면 AI 코치가 발표 전체를 다시 보고, **구간별로 무엇을 잘했고 무엇을 고쳐야 하는지** 알려줍니다. 연습할수록 성장이 데이터로 쌓이는 경험을 제공합니다.

### 핵심 기능

#### 1. 멀티모달 분석
업로드하면 끝. 음성·언어·동작을 동시에 분석합니다.

| 영역 | 분석 항목 |
|---|---|
| 🗣️ **음성** | 발화 속도(분당 음절) · 무음 구간 · 필러 단어 ("음", "어") |
| 📝 **언어** | STT 기반 문장 분리 · 의미 단위 구간 분리 |
| 👁️ **시선·자세** | 카메라 응시율 · 자세 안정성 |
| 🤲 **제스처** | 손동작 활용도 · 불필요한 반복 동작 |

#### 2. 구간별 분석과 피드백
발표를 의미 단위로 자동 분할하고, **각 구간마다 발표 습관 결과**와 개선 코멘트를 제공합니다.

#### 3. 회차별 성장 추이
같은 발표를 여러 번 연습할수록 진짜 가치가 드러납니다.<br/>
회차를 거듭하며 **어떤 지표가 좋아졌는지, 어디서 정체됐는지** 한눈에 확인하세요.

---

## 주요 서비스 화면

<p align="center">
  <img src="./docs/images/screenshots/landing.webp" alt="Podium 첫 화면: 왼쪽에 「발표 연습, 혼자서도 쉽게!」 제목과 시작 버튼, 오른쪽에 노트북 화면 속 발표 장면 위로 돋보기를 움직이면 AI가 읽어낸 제스처·시선·목소리 분석이 보인다" width="100%"/>
  <br/>
  <sub>첫 화면 — 커서로 돋보기를 움직이면 AI가 발표 장면에서 읽어내는 것들(제스처·시선·목소리)이 보여요</sub>
</p>

<details>
<summary><b>📊 단일 발표 분석</b> — 분석 대시보드에서 구간별 분석 제공</summary>
<br/>
<p align="center">
  <img src="./docs/images/screenshots/single-1.webp" alt="단일 발표 분석 화면 위쪽: 종합 피드백 요약과 발표 길이·필러 단어·설명 제스처·얼굴/머리 만지기 수치, 구간별 필러 단어 빈도 꺾은선 그래프, 구간 표시가 있는 영상 타임라인과 분석 스크립트" width="100%"/>
  <br/>
  <sub>종합 피드백 · 구간별 지표 그래프 · 구간별 영상 타임라인과 분석 스크립트</sub>
</p>
<p align="center">
  <img src="./docs/images/screenshots/single-2.webp" alt="단일 발표 분석 화면 아래쪽: 도입·문제제시·해결방안·마무리 구간마다 잘함/보통 등급과 근거 시각이 붙은 잘한 점·개선점 피드백" width="100%"/>
  <br/>
  <sub>구간별 AI 피드백 — 구간마다 등급과 근거 시각이 붙은 잘한 점 · 개선점</sub>
</p>
</details>

<details>
<summary><b>🔍 회차 비교 분석</b> — 발표 2개를 선택해 변화 확인</summary>
<br/>
<p align="center">
  <img src="./docs/images/screenshots/compare-1.webp" alt="회차 비교 화면 위쪽: 2회차와 5회차의 시선 맞춤·필러·무음 비율·말하기 속도·말 더듬·부정적 제스처를 겹쳐 그린 레이더 차트와, 나아진 점·남은 과제를 정리한 AI 비교 피드백" width="100%"/>
  <br/>
  <sub>총 지표 비교 레이더 차트 · AI 비교 피드백(나아진 점 / 남은 과제)</sub>
</p>
<p align="center">
  <img src="./docs/images/screenshots/compare-2.webp" alt="회차 비교 화면 아래쪽: 도입 구간끼리 맞대어 지표를 막대로 비교하고, 두 회차 영상과 스크립트를 나란히 보여주며 두 회차에서 같은 문장을 노란색으로 표시" width="100%"/>
  <br/>
  <sub>구간별 비교 — 같은 성격의 구간끼리 지표 · 영상 · 스크립트를 나란히</sub>
</p>
</details>

<details>
<summary><b>📈 회차별 성장 추이</b> — 누적된 연습에 따른 변화 추이 확인</summary>
<br/>
<p align="center">
  <img src="./docs/images/screenshots/growth.webp" alt="폴더 화면: 왼쪽에 1·2·4·5회차 발표 세션 목록, 오른쪽에 필러·말하기 속도·무음 비율·말 더듬·일반 제스처·부정적 제스처 탭이 있는 종합추이 꺾은선 그래프" width="100%"/>
  <br/>
  <sub>폴더별 발표 세션 목록과 지표별 종합 추이 그래프</sub>
</p>
</details>

---

## AI 분석 파이프라인

발표 영상 한 편이 음성 분석 → 구간 분리 → 동작 분석 → AI 피드백 순서로 처리됩니다.

<p align="center">
  <img src="./docs/images/ai-pipeline.png" alt="AI 분석 파이프라인: 발표 영상 → 음성 분석(SeloWhisper STT) → 구간 분리(GPT-4.1) → 동작 분석(Gemini VLM) → AI 피드백(GPT-4.1)" width="100%"/>
</p>

---

## 왜 이 지표를 측정하나요?

Podium 은 발표를 점수로 채점하지 않고, 필러·멈춤·제스처처럼 **관찰할 수 있는 행동**만 셉니다. 어떤 행동을 셀지는 아래 연구들과 같은 방향으로 골랐습니다. 지적 기준값(필러 3회, 3초 멈춤 등)은 논문에서 가져온 값이 아니라 실제 발표 녹음으로 측정하고 조정한 값입니다.

| 지표 | 측정하는 이유 |
|---|---|
| 🗣️ **필러** ("음", "어") | 듣는 사람은 "음"을 불안이나 준비 부족의 신호로 여기는 경향이 있었고 [2], 대본 없는 발화에서도 필러는 화자를 덜 준비되고 덜 확신하는 사람으로 보이게 했습니다 [3]. 영어 합성 음성 실험에서는 필러·속도·음높이 중 필러가 "자신감 있게 들리는 정도"에 가장 큰 영향을 줬습니다 [4]. 본인은 알아채기 어려워서 자동으로 세어 위치와 함께 보여 줍니다. |
| 🗣️ **긴 멈춤** | 무음이 필러보다 나쁜 인상을 준 연구도 있습니다 [2]. 짧은 쉼은 지적하지 않고, 긴 멈춤이 반복될 때만 짚습니다. |
| 🗣️ **발화 속도** | 한국어 발화 속도 연구는 휴지를 포함한 말 속도와 휴지를 뺀 조음 속도를 구분합니다 [7]. Podium 도 두 가지를 따로 계산하고, 어절 대신 분당 음절로 셉니다. |
| 🤲 **얼굴 만지기 · 물건 만지작거리기** | 자기 몸이나 물건을 만지는 동작(적응자, adaptor)은 각성·불안 같은 내적 상태를 드러내고 [5], 대화 중 자기 접촉이 잦을수록 상태 불안이 높았습니다 [6]. |
| 🤲 **팔짱** | 발표 중 팔을 교차하거나 포개는 동작을 부적절한 행동으로 보는 연구가 있어 [8] "닫힌 자세"로 분류합니다. |
| 🤲 **설명 제스처** | 말의 내용을 보여 주는 제스처(illustrator)라 [5] 긍정으로 분류합니다. 다만 많고 적음은 사람마다 다른 발표 스타일이라 지적하지 않습니다. |
| 👁️ **시선 · 자세 · 위치 이동** | 발표 전문가들이 꼽은 비언어 행동의 7개 영역(자세·제스처·표정·시선·무대 활용·목소리 등)에 해당합니다 [1]. 표정은 측정하지 않습니다. |

### 남과 비교하기보다 지난 회차의 나와 비교합니다

다른 사람과의 순위 대신, 같은 발표의 이전 회차와 지표를 나란히 놓고 지난번 개선점이 해결됐는지(해결됨 · 좋아짐 · 여전함 · 새로 생김) 보여 줍니다. 좋아짐·나빠짐 판정도 코드가 계산합니다.

### 참고문헌

1. Schneider, J., Börner, D., van Rosmalen, P., & Specht, M. (2017). Presentation Trainer: What experts and computers can tell about your nonverbal communication. *Journal of Computer Assisted Learning, 33*(2), 164–177. https://eric.ed.gov/?id=EJ1132244
2. Christenfeld, N. (1995). Does it hurt to say um? *Journal of Nonverbal Behavior, 19*, 171–186. https://doi.org/10.1007/BF02175503
3. Lee, J. H. N., & Papafragou, A. (2026). Disfluency in spontaneous speech: Social attribution and behavioral consequences. *Proceedings of the Annual Meeting of the Cognitive Science Society, 48*. https://escholarship.org/uc/item/8579j2fh
4. Kirkland, A., Lameris, H., Székely, É., & Gustafson, J. (2022). Where's the uh, hesitation? The interplay between filled pause location, speech rate and fundamental frequency in perception of confidence. *Interspeech 2022*. https://www.speech.kth.se/stance/papers/kirkland22_interspeech.pdf
5. Andersen, P. A. (1999). *Nonverbal communication: Forms and functions*. Mayfield.
6. Pang, H. T., Canarslan, F., & Chu, M. (2022). Individual differences in conversational self-touch frequency correlate with state anxiety. *Journal of Nonverbal Behavior, 46*(3), 299–319. https://doi.org/10.1007/s10919-022-00402-9
7. 이나라, 신지영, 유도영, 김경화 (2017). 한국어 발화 속도의 지역, 성별, 세대에 따른 특징 연구. *말소리와 음성과학, 9*(1), 27–39. https://doi.org/10.13064/KSSS.2017.9.1.027
8. Zhou, H., Fujimoto, Y., Kanbara, M., & Kato, H. (2021). Virtual reality as a reflection technique for public speaking training. *Applied Sciences, 11*(9), 3988. https://doi.org/10.3390/app11093988

---

## 시스템 아키텍처

프론트엔드는 Vercel, 백엔드와 DB는 AWS EC2의 Docker 환경에서 운영하며, STT·LLM·VLM·소셜 로그인은 외부 API로 연동합니다.

<p align="center">
  <img src="./docs/images/system-architecture.png" alt="시스템 아키텍처: 개발자가 GitHub에 push하면 Vercel(Next.js 14 프론트엔드)에 자동 배포되고, 사용자는 HTTPS로 접속한다. 프론트엔드는 REST API로 AWS EC2의 Docker(Caddy 웹 서버, FastAPI 애플리케이션 서버, PostgreSQL)와 통신하고, FastAPI가 Serverless GPU, LLM(피드백), VLM(영상 분석), 소셜 로그인 외부 API를 호출" width="100%"/>
</p>

---

## 기술 스택

<div align="center">

**Frontend**<br/>
![Next.js](https://img.shields.io/badge/Next.js_14-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)
![TailwindCSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)

**Backend**<br/>
![Python](https://img.shields.io/badge/Python_3.13-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white)

**AI / Analysis**<br/>
![OpenAI](https://img.shields.io/badge/GPT--4.1-412991?style=flat-square&logo=openai&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini_VLM-8E75B2?style=flat-square&logo=googlegemini&logoColor=white)
![SeloWhisper](https://img.shields.io/badge/SeloWhisper_STT-FFD21E?style=flat-square&logo=huggingface&logoColor=black)
![FFmpeg](https://img.shields.io/badge/FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white)
![OpenCV](https://img.shields.io/badge/OpenCV-5C3EE8?style=flat-square&logo=opencv&logoColor=white)

**Infra**<br/>
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)
![Vercel](https://img.shields.io/badge/Vercel-000000?style=flat-square&logo=vercel&logoColor=white)
![AWS EC2](https://img.shields.io/badge/AWS_EC2-FF9900?style=flat-square&logo=amazonec2&logoColor=white)
![Caddy](https://img.shields.io/badge/Caddy-1F88C0?style=flat-square&logo=caddy&logoColor=white)
![Modal](https://img.shields.io/badge/Modal_Serverless_GPU-7FEE64?style=flat-square&logoColor=black)

</div>

## 팀

CBNU 2026 캡스톤디자인

### 최은재
`PM` `Backend` `DB`
- DB 스키마 설계 및 마이그레이션 관리
- 프로젝트 · 세션 · 분석 결과 REST API 설계 및 구현
- AI 파이프라인 설계 및 구현
- 서비스 배포 및 서버 환경 구성
- UI 디자인 개선

### 홍진수
`Frontend`
- 서비스 화면 설계 및 UI 컴포넌트 구현
- 분석 결과 · 회차별 추이 시각화
- AI 파이프라인 설계 및 구현


---

## 로컬 실행

**사전 준비:** Docker, Python 3.11+, Node.js 18+, ffmpeg

```bash
# 터미널 1: DB + 백엔드 (http://localhost:8000)
docker compose up -d postgres
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-pipeline.txt
cp .env.example .env    # OPENAI_API_KEY, GEMINI_API_KEY 입력
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

```bash
# 터미널 2: 프론트엔드 (http://localhost:3000)
cd frontend
npm install
cp .env.local.example .env.local
npm run dev
```

> STT는 기본 설정에서 로컬로 실행되며, 첫 실행 때 모델을 내려받습니다.

---

## 개발 가이드

- 팀원용 빠른 시작 / 폴더 구조 / 진행 상황 / 컨벤션 → [`docs/개발가이드.md`](./docs/개발가이드.md)
- 상세 컨텍스트 / 결정사항 / 임시 코드 → [`docs/CLAUDE.md`](./docs/CLAUDE.md)

---

## 오픈소스 라이선스

Podium 은 아래 오픈소스와 외부 서비스를 사용합니다. 각 구성 요소의 저작권과 라이선스는 원저작자에게 있습니다.

<details>
<summary><b>사용한 오픈소스 목록</b></summary>
<br/>

**AI 모델**

| 이름 | 용도 | 라이선스 |
|---|---|---|
| [SeloWhisper-ko-disfluency](https://huggingface.co/rearleg/SeloWhisper-ko-disfluency) | 한국어 STT + 필러·반복 태그 (Whisper large-v3-turbo 파인튜닝) | MIT |
| [OpenAI Whisper](https://github.com/openai/whisper) | SeloWhisper 의 기반 모델 | MIT |

**Backend**

| 이름 | 용도 | 라이선스 |
|---|---|---|
| [FastAPI](https://github.com/fastapi/fastapi) · [Uvicorn](https://github.com/encode/uvicorn) | API 서버 | MIT · BSD-3-Clause |
| [Pydantic](https://github.com/pydantic/pydantic) | 요청·설정 검증 | MIT |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) · [Alembic](https://github.com/sqlalchemy/alembic) | ORM · 마이그레이션 | MIT |
| [psycopg](https://github.com/psycopg/psycopg) | PostgreSQL 드라이버 | LGPL-3.0 |
| [python-jose](https://github.com/mpdavis/python-jose) · [bcrypt](https://github.com/pyca/bcrypt) | JWT · 비밀번호 해싱 | MIT · Apache-2.0 |
| [PyTorch](https://github.com/pytorch/pytorch) · [Transformers](https://github.com/huggingface/transformers) | STT 모델 실행 | BSD-3-Clause · Apache-2.0 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | STT 보조 백엔드 | MIT |
| [librosa](https://github.com/librosa/librosa) | 음향 분석 | ISC |
| [OpenCV](https://github.com/opencv/opencv-python) | 영상 프레임 처리 | Apache-2.0 |
| [FFmpeg](https://ffmpeg.org) | 오디오 추출·영상 자르기·회전 (별도 프로그램으로 호출) | LGPL-2.1+ / GPL-2.0+ (빌드에 따라) |
| [openai-python](https://github.com/openai/openai-python) · [google-genai](https://github.com/googleapis/python-genai) · [Modal](https://github.com/modal-labs/modal-client) | 외부 API SDK | Apache-2.0 |
| [httpx](https://github.com/encode/httpx) · [Requests](https://github.com/psf/requests) | HTTP 클라이언트 | BSD-3-Clause · Apache-2.0 |
| [boto3](https://github.com/boto/boto3) | 원본 영상 S3 저장 | Apache-2.0 |

**Frontend**

| 이름 | 용도 | 라이선스 |
|---|---|---|
| [Next.js](https://github.com/vercel/next.js) · [React](https://github.com/facebook/react) | 웹 프레임워크 | MIT |
| [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss) | 스타일 | MIT |
| [Recharts](https://github.com/recharts/recharts) | 그래프 | MIT |
| [Lucide](https://github.com/lucide-icons/lucide) | 아이콘 | ISC |
| [MediaPipe](https://github.com/google-ai-edge/mediapipe) | 촬영 배경 블러 | Apache-2.0 |
| [Pretendard](https://github.com/orioncactus/pretendard) · [Geist](https://github.com/vercel/geist-font) | 글꼴 | SIL OFL 1.1 |

**Infra**

| 이름 | 용도 | 라이선스 |
|---|---|---|
| [PostgreSQL](https://www.postgresql.org) | 데이터베이스 | PostgreSQL License |
| [Caddy](https://github.com/caddyserver/caddy) | 웹 서버 · 자동 HTTPS | Apache-2.0 |
| [RustFS](https://github.com/rustfs/rustfs) | 로컬 개발용 S3 호환 저장소 | Apache-2.0 |

</details>

**외부 API** — OpenAI(GPT-4.1), Google Gemini, Modal, Google 로그인, AWS S3는 오픈소스가 아니라 각 서비스의 이용약관에 따라 사용합니다.
