# 원본 영상 S3 저장

원본 영상(`full_video.*`)만 S3 에 둔다. 다시 찍지 않으면 되살릴 수 없는 파일이라서다.
청크·오디오·VLM 청크는 원본에서 다시 만들 수 있으므로 지금처럼 서버 디스크에 둔다.
코드 설명은 `backend/app/services/object_store.py` 맨 위 주석에 있다.

| | 바꾸기 전 | 바꾼 뒤 (`STORAGE_BACKEND=s3`) |
|---|---|---|
| 업로드 | 브라우저 → API 서버(영상 전체를 메모리에 읽음) → EBS | 브라우저 → S3 직접 (presigned PUT, 15분 유효) |
| 재생·다운로드 | API 서버가 파일을 직접 보냄 | API 가 권한 확인 뒤 S3 주소로 302 (1시간 유효) |
| 분석 | EBS 의 파일을 바로 읽음 | 업로드 완료 직후 서버로 미리 받아 둠 → 분석 후 사본 삭제 |
| 삭제 | 로컬 폴더 삭제 | 로컬 폴더 + S3 `sessions/<id>/` 삭제 |

`STORAGE_BACKEND=local` 이면 예전과 똑같이 동작한다. 바꾸기 전 세션은 DB 경로가 로컬 경로라 섞여 있어도 재생·분석된다.

## 파일

| 파일 | 내용 |
|---|---|
| `cors.json` | 브라우저가 S3 에 바로 PUT 할 수 있게 프론트 도메인만 허용 |
| `lifecycle.json` | 미완료 멀티파트 업로드 1일 뒤 정리, `sessions/` 30일 뒤 Standard-IA |
| `iam-policy.json` | EC2 인스턴스 역할용 최소 권한 (`sessions/*` 읽기·쓰기·삭제 + 목록) |
| `dev-init.sh` | 로컬 S3(RustFS) 버킷 생성 + CORS (루트 `docker-compose.yml` 의 `s3-init`) |

## 운영 적용 순서

> 아래 명령은 AWS 리소스를 만든다. 비용이 생기므로 AWS Budgets 알림을 먼저 걸어 둔다.
> `BUCKET` 은 전 세계에서 유일해야 한다 (예: `podium-videos-<계정ID>`).

```bash
BUCKET=podium-videos-<계정ID>
REGION=ap-southeast-2   # EC2 와 같은 리전 (시드니)
```

1. 버킷 만들기. 퍼블릭 접근 차단은 새 버킷의 기본값이라 그대로 둔다 (영상은 presigned URL 로만 열린다).

   ```bash
   aws s3api create-bucket --bucket $BUCKET --region $REGION \
     --create-bucket-configuration LocationConstraint=$REGION
   aws s3api get-public-access-block --bucket $BUCKET
   ```

2. CORS 와 수명주기 규칙

   ```bash
   aws s3api put-bucket-cors --bucket $BUCKET --cors-configuration file://deploy/s3/cors.json
   aws s3api put-bucket-lifecycle-configuration --bucket $BUCKET \
     --lifecycle-configuration file://deploy/s3/lifecycle.json
   ```

3. EC2 인스턴스 역할. 액세스 키를 서버에 두지 않는다.
   - `iam-policy.json` 의 `BUCKET_NAME` 을 버킷 이름으로 바꿔 정책을 만들고, EC2 용 역할에 붙여 인스턴스에 연결한다.
   - API 는 Docker 컨테이너 안에서 돈다. 컨테이너에서 인스턴스 메타데이터(IMDSv2)로 자격 증명을 받으려면
     응답 홉 제한이 2 이상이어야 한다.

   ```bash
   aws ec2 modify-instance-metadata-options --region $REGION --instance-id <인스턴스ID> \
     --http-tokens required --http-put-response-hop-limit 2
   ```

4. `deploy/.env` 에 추가하고 API 를 다시 띄운다.

   ```
   STORAGE_BACKEND=s3
   S3_BUCKET=podium-videos-<계정ID>
   S3_REGION=ap-southeast-2
   ```

   `S3_REGION` 이 버킷 리전과 다르면 presigned URL 서명이 맞지 않아 업로드가 실패한다.
   boto3 가 새로 들어갔으므로 이미지를 다시 빌드한다 (`docker compose -f docker-compose.prod.yml up -d --build`).

5. 확인
   - 촬영 1회 → 관리자 화면 실행 기록에서 동작 분석 `download_sec`·`extract_sec`·`vlm_sec` 확인
   - `aws s3 ls s3://$BUCKET/sessions/ --recursive` 에 `full_video.*` 가 생겼는지
   - 대시보드 재생·구간 이동·다운로드, 세션 삭제 후 객체가 지워졌는지

되돌리기: `STORAGE_BACKEND=local` 로 바꾸면 새 영상은 다시 EBS 에 저장된다. S3 에 올라간 영상은
`S3_BUCKET` 을 남겨 두면 계속 재생·삭제된다.

## 프론트 배포 순서

백엔드를 먼저 배포한다. 새 프론트는 `/video/upload-url` 이 404 이면 예전 방식(`POST /video`)으로 올리고,
예전 프론트가 `POST /video` 로 보내도 새 백엔드는 받아서 S3 에 올리므로 어느 순서로 섞여도 업로드는 된다.

## 로컬에서 시험

```bash
docker compose --profile s3 up -d      # RustFS(:9000, 콘솔 :9001) + 버킷 생성
```

`backend/.env`

```
STORAGE_BACKEND=s3
S3_BUCKET=podium-videos
S3_ENDPOINT_URL=http://localhost:9000
S3_PUBLIC_ENDPOINT_URL=http://localhost:9000
```

boto3 는 `.env` 가 아니라 환경 변수에서 키를 읽으므로 API 를 띄우는 셸에서
`export AWS_ACCESS_KEY_ID=podium AWS_SECRET_ACCESS_KEY=podium-dev-secret` 를 먼저 한다.

## 비용 메모 (시드니 리전)

- 지금 규모(영상 약 1.4GB)에서는 보관 비용이 월 몇 센트라 Standard 와 Standard-IA 차이가 거의 없다.
  IA 로 옮기는 이유는 "지난 회차 영상은 거의 다시 열지 않는다"는 접근 패턴에 맞추려는 것이다.
- Standard-IA 는 꺼낼 때 GB 당 요금이 붙고 최소 30일치 보관료를 낸다. 128KB 미만 객체는 옮겨지지 않는다.
- 같은 리전 EC2 ↔ S3 전송은 무료, 브라우저 재생·다운로드(인터넷 송신)는 GB 당 과금된다.
