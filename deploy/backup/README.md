# DB 백업 / 복원 검증

백업 파일이 "있다"가 아니라 "복원된다"를 매번 확인한다. [`backup_verify.py`](./backup_verify.py) 가 한 번에 처리한다.

1. 운영 DB 에서 스냅샷을 잡고, 그 시점의 테이블별 행 수·내용 체크섬(md5)과 시퀀스 값을 센다.
2. 같은 스냅샷으로 `pg_dump -Fc` 한다. 백업 중에 쓰기가 있어도 1과 2가 같은 시점을 본다.
3. 운영과 같은 이미지로 임시 Postgres 컨테이너를 띄워(포트 없음) `pg_restore` 한다.
4. 복원된 DB 에서 1을 다시 센다. 테이블은 행 수·체크섬이 똑같아야 하고, 시퀀스는 복원값이 원본 이상이어야 한다.
5. 결과를 `/var/backups/podium/verify-log.jsonl` 에 한 줄씩 남기고, 14일 지난 덤프를 지운다(가장 최근의 검증 통과 덤프는 항상 남긴다).

```bash
# 설치 (서버에서 한 번 — 사용자·경로가 다르면 .service 의 User·WorkingDirectory 를 고친다)
sudo install -d -o ubuntu -g ubuntu /var/backups/podium
sudo cp ~/Podium/deploy/backup/podium-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now podium-backup.timer     # 매일 04:00 KST

# 지금 한 번 돌려 보기 / 결과 확인
sudo systemctl start podium-backup.service
systemctl status podium-backup.service              # 검증 실패면 failed
tail -n 1 /var/backups/podium/verify-log.jsonl
systemctl list-timers podium-backup.timer
```

기록에 남는 값:

| 키 | 뜻 |
|---|---|
| `status` | `ok` / `mismatch`(복원본이 원본과 다름) / `error`(백업·복원 실패) |
| `rto_sec` | 임시 DB 를 띄워 복원하고 검증까지 끝난 시간. DB 복원에 걸리는 시간(RTO)의 실측값 |
| `since_last_ok_hours` | 직전 검증 통과 백업으로부터 지난 시간. 이번 백업이 실패했다면 잃을 수 있는 데이터의 범위(RPO) |
| `tables` / `rows` | 검증한 테이블 수와 전체 행 수 |
| `dump_bytes` / `sha256` | 덤프 크기와 해시 (나중에 파일이 바뀌었는지 확인용) |

> 덤프는 지금 EC2 와 같은 EBS 에 있다. 인스턴스나 볼륨이 사라지면 백업도 같이 사라지므로, S3 같은 다른 곳으로 복사하는 것이 다음 단계다.

수동으로 백업만 받을 때 (`deploy/` 에서):

```bash
docker compose -f docker-compose.prod.yml exec -T postgres pg_dump -U podium -Fc podium > podium_$(date +%F).dump
```

로컬에서 시험할 때 (루트의 개발용 DB):

```bash
python3 deploy/backup/backup_verify.py --compose-file docker-compose.yml --backup-dir /tmp/podium-backup
```
