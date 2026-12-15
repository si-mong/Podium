#!/usr/bin/env python3
"""Podium DB 백업 → 임시 DB 에 실제로 복원 → 원본과 같은지 검증.

백업 파일이 "있다"가 아니라 "복원된다"를 매번 확인한다. 순서:
  1. 운영 DB 에서 스냅샷을 하나 잡는다 (pg_export_snapshot).
  2. 그 스냅샷 기준으로 테이블별 행 수·내용 체크섬, 시퀀스 값을 센다.
  3. 같은 스냅샷으로 pg_dump 한다 → 백업 도중 쓰기가 있어도 1·2·3 이 같은 시점을 본다.
  4. 같은 버전의 임시 Postgres 컨테이너를 띄워 pg_restore 한다.
  5. 복원된 DB 에서 2 를 다시 세어 원본과 하나라도 다르면 실패.
  6. 결과를 JSON 한 줄로 verify-log.jsonl 에 남긴다 (RTO·RPO 기록용).

호스트에서 실행한다 (파이썬 표준 라이브러리 + docker 만 필요).
    python3 deploy/backup/backup_verify.py                               # 운영 (deploy/docker-compose.prod.yml)
    python3 deploy/backup/backup_verify.py --compose-file docker-compose.yml --backup-dir /tmp/podium-backup   # 로컬

종료 코드: 0 = 백업·복원·검증 모두 성공, 1 = 어느 하나라도 실패 (systemd 에서 failed 로 보인다).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# 체크섬은 행을 글자로 바꿔 만든다. 시간대·날짜 형식·실수 자릿수가 세션마다 다르면
# 같은 데이터도 글자가 달라지므로 원본·복원 양쪽에 같은 설정을 건다.
PGOPTIONS = "-c TimeZone=UTC -c DateStyle=ISO -c extra_float_digits=3"

# 임시 DB 준비를 기다리는 시간(초). 첫 실행은 이미지 내려받기가 끼어 더 걸릴 수 있다.
READY_TIMEOUT_SEC = 120


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--compose-file", type=Path, default=REPO_ROOT / "deploy" / "docker-compose.prod.yml",
                   help="원본 DB 가 있는 compose 파일 (기본: deploy/docker-compose.prod.yml)")
    p.add_argument("--service", default="postgres", help="compose 안의 DB 서비스 이름 (기본 postgres)")
    p.add_argument("--db-user", default="podium")
    p.add_argument("--db-name", default="podium")
    p.add_argument("--backup-dir", type=Path, default=Path("/var/backups/podium"),
                   help="덤프·검증 기록을 둘 폴더 (기본 /var/backups/podium)")
    p.add_argument("--keep-days", type=int, default=14,
                   help="이 일수보다 오래된 덤프는 지운다. 가장 최근의 검증 통과 덤프는 항상 남긴다 (기본 14)")
    p.add_argument("--restore-image", default=None,
                   help="임시 복원용 이미지. 생략하면 원본 컨테이너와 같은 이미지를 쓴다")
    return p.parse_args()


# ── docker 명령 ─────────────────────────────────────────────────────────────

def src_exec(args, *cmd: str) -> list[str]:
    """원본 DB 컨테이너 안에서 실행할 명령."""
    base = ["docker", "compose", "-f", str(args.compose_file), "exec", "-T", "-e", f"PGOPTIONS={PGOPTIONS}"]
    return base + [args.service, *cmd]


def tmp_exec(container: str, *cmd: str) -> list[str]:
    """임시 복원 컨테이너 안에서 실행할 명령."""
    return ["docker", "exec", "-i", "-e", f"PGOPTIONS={PGOPTIONS}", container, *cmd]


def psql_args(user: str, db: str, host: str | None = None) -> list[str]:
    a = ["psql", "-U", user, "-d", db, "-At", "-q", "-v", "ON_ERROR_STOP=1", "-F", "\t"]
    return a + (["-h", host] if host else [])


def run(cmd: list[str], *, input: str | None = None) -> str:
    r = subprocess.run(cmd, input=input, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"명령 실패 ({r.returncode}): {' '.join(cmd[:6])} …\n{r.stderr.strip()}")
    return r.stdout


def source_image(args) -> str:
    """원본 DB 컨테이너의 이미지 → 같은 메이저 버전으로 복원하기 위해."""
    cid = run(["docker", "compose", "-f", str(args.compose_file), "ps", "-q", args.service]).strip()
    if not cid:
        raise RuntimeError(f"{args.service} 컨테이너가 떠 있지 않습니다 ({args.compose_file})")
    return run(["docker", "inspect", "-f", "{{.Config.Image}}", cid]).strip()


# ── 지문(fingerprint): 테이블별 행 수·체크섬 + 시퀀스 값 ──────────────────────

TABLES_SQL = """
SELECT format('%I.%I', schemaname, tablename)
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
ORDER BY 1;
"""


def fingerprint_sql(tables: list[str]) -> str:
    parts = [
        f"SELECT 'table {t}', count(*), md5(coalesce(string_agg(r::text, E'\\n' ORDER BY r::text), '')) FROM {t} r"
        for t in tables
    ]
    parts.append("SELECT format('seq %I.%I', schemaname, sequencename), coalesce(last_value, 0), '' FROM pg_sequences")
    return "\nUNION ALL\n".join(parts) + "\nORDER BY 1;\n"


def parse_fingerprint(out: str) -> dict[str, dict]:
    fp = {}
    for line in out.splitlines():
        name, n, digest = line.split("\t")
        fp[name] = {"rows" if name.startswith("table ") else "value": int(n), **({"md5": digest} if digest else {})}
    return fp


def in_snapshot(snapshot: str, sql: str) -> str:
    """내보낸 스냅샷 안에서 SQL 을 실행하는 스크립트."""
    return (f"BEGIN ISOLATION LEVEL REPEATABLE READ;\nSET TRANSACTION SNAPSHOT '{snapshot}';\n"
            f"{sql}\nCOMMIT;\n")


# ── 단계별 실행 ─────────────────────────────────────────────────────────────

def backup(args, dump_path: Path) -> dict:
    """스냅샷을 잡고 → 지문 → 같은 스냅샷으로 pg_dump."""
    holder = subprocess.Popen(src_exec(args, *psql_args(args.db_user, args.db_name)),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        holder.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ;\nSELECT pg_export_snapshot();\n")
        holder.stdin.flush()
        snapshot = holder.stdout.readline().strip()
        if not snapshot:
            raise RuntimeError(f"스냅샷을 잡지 못했습니다: {holder.stderr.read().strip()}")

        psql = src_exec(args, *psql_args(args.db_user, args.db_name))
        tables = run(psql, input=in_snapshot(snapshot, TABLES_SQL)).split()
        fp = parse_fingerprint(run(psql, input=in_snapshot(snapshot, fingerprint_sql(tables))))

        t0 = time.monotonic()
        partial = dump_path.with_suffix(".partial")
        with partial.open("wb") as f:
            r = subprocess.run(src_exec(args, "pg_dump", "-U", args.db_user, "-d", args.db_name,
                                        "-Fc", f"--snapshot={snapshot}"),
                               stdout=f, stderr=subprocess.PIPE)
        if r.returncode != 0:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"pg_dump 실패: {r.stderr.decode(errors='replace').strip()}")
        partial.rename(dump_path)
        dump_sec = time.monotonic() - t0
    finally:
        try:
            if holder.poll() is None:
                holder.stdin.write("COMMIT;\n")
                holder.stdin.close()
            holder.wait(timeout=30)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            holder.kill()

    return {"fingerprint": fp, "dump_sec": round(dump_sec, 2)}


def restore_and_fingerprint(args, dump_path: Path, image: str) -> dict:
    """임시 컨테이너를 띄워 복원하고 지문을 뜬다. 컨테이너는 끝나면 항상 지운다."""
    name = f"podium-restore-verify-{uuid.uuid4().hex[:8]}"
    verify_db = f"{args.db_name}_verify"
    t0 = time.monotonic()
    # 포트를 열지 않는다(외부 접근 없음). --rm 이라 멈추면 컨테이너와 익명 볼륨이 같이 지워진다.
    run(["docker", "run", "-d", "--rm", "--name", name,
         "-e", f"POSTGRES_USER={args.db_user}", "-e", f"POSTGRES_DB={verify_db}",
         "-e", "POSTGRES_HOST_AUTH_METHOD=trust", image])
    try:
        # 이미지의 초기화 단계에서는 TCP 를 열지 않는다 → 127.0.0.1 로 붙어야 진짜 준비된 서버다.
        deadline = time.monotonic() + READY_TIMEOUT_SEC
        while subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", args.db_user,
                              "-d", verify_db], capture_output=True).returncode != 0:
            if time.monotonic() > deadline:
                raise RuntimeError(f"임시 DB 가 {READY_TIMEOUT_SEC}초 안에 준비되지 않았습니다")
            time.sleep(1)
        ready_sec = time.monotonic() - t0

        t1 = time.monotonic()
        with dump_path.open("rb") as f:
            r = subprocess.run(tmp_exec(name, "pg_restore", "-h", "127.0.0.1", "-U", args.db_user,
                                        "-d", verify_db, "--exit-on-error"),
                               stdin=f, capture_output=True)
        if r.returncode != 0:
            raise RuntimeError(f"pg_restore 실패: {r.stderr.decode(errors='replace').strip()}")
        restore_sec = time.monotonic() - t1

        psql = tmp_exec(name, *psql_args(args.db_user, verify_db, host="127.0.0.1"))
        tables = run(psql, input=TABLES_SQL).split()
        fp = parse_fingerprint(run(psql, input=fingerprint_sql(tables)))
        rto_sec = time.monotonic() - t0
    finally:
        subprocess.run(["docker", "stop", "-t", "5", name], capture_output=True)

    return {"fingerprint": fp, "ready_sec": round(ready_sec, 2),
            "restore_sec": round(restore_sec, 2), "rto_sec": round(rto_sec, 2)}


def compare(src: dict, dst: dict) -> list[str]:
    """테이블은 행 수·체크섬이 똑같아야 하고, 시퀀스는 복원값이 원본 이상이어야 한다.

    시퀀스는 트랜잭션 밖에서 움직여서 pg_dump 가 스냅샷보다 늦은 값을 읽는다
    (백업 중에 INSERT 가 있으면 복원값이 조금 더 크다 — 2026-12-15 실험으로 확인).
    더 큰 건 문제가 없고, 작으면 복원 후 새 행의 id 가 기존 행과 부딪치므로 실패로 본다.
    """
    problems = []
    for key in sorted(src.keys() | dst.keys()):
        if key not in dst:
            problems.append(f"{key}: 복원본에 없음")
        elif key not in src:
            problems.append(f"{key}: 원본에 없음")
        elif key.startswith("seq "):
            if dst[key]["value"] < src[key]["value"]:
                problems.append(f"{key}: 복원값 {dst[key]['value']} < 원본 {src[key]['value']}")
        elif src[key] != dst[key]:
            problems.append(f"{key}: 원본 {src[key]} ≠ 복원 {dst[key]}")
    return problems


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ── 기록과 정리 ─────────────────────────────────────────────────────────────

def read_log(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    entries = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def prune(backup_dir: Path, keep_days: int, entries: list[dict]) -> list[str]:
    """오래된 덤프를 지운다. 가장 최근의 검증 통과 덤프는 기간이 지나도 남긴다."""
    passed = [e["dump_file"] for e in entries if e.get("status") == "ok" and e.get("dump_file")]
    keep = passed[-1] if passed else None
    cutoff = time.time() - keep_days * 86400
    removed = []
    for f in sorted(backup_dir.glob("podium_*.dump")):
        if f.name != keep and f.stat().st_mtime < cutoff:
            f.unlink()
            removed.append(f.name)
    return removed


def main() -> int:
    args = parse_args()
    args.backup_dir.mkdir(parents=True, exist_ok=True)
    log_path = args.backup_dir / "verify-log.jsonl"
    history = read_log(log_path)

    started = dt.datetime.now(dt.timezone.utc)
    dump_path = args.backup_dir / f"podium_{started:%Y%m%dT%H%M%SZ}.dump"
    result: dict = {"started_at": started.isoformat(timespec="seconds"), "dump_file": dump_path.name}

    # RPO: 이 백업이 실패하면 잃을 수 있는 데이터의 최대 시간 = 직전 성공 백업으로부터 지난 시간
    last_ok = next((e for e in reversed(history) if e.get("status") == "ok"), None)
    if last_ok:
        prev = dt.datetime.fromisoformat(last_ok["started_at"])
        result["since_last_ok_hours"] = round((started - prev).total_seconds() / 3600, 2)

    try:
        image = args.restore_image or source_image(args)
        src = backup(args, dump_path)
        result.update(dump_sec=src["dump_sec"], dump_bytes=dump_path.stat().st_size,
                      sha256=sha256(dump_path), restore_image=image)
        dst = restore_and_fingerprint(args, dump_path, image)
        result.update(ready_sec=dst["ready_sec"], restore_sec=dst["restore_sec"], rto_sec=dst["rto_sec"])

        tables = {k: v for k, v in src["fingerprint"].items() if k.startswith("table ")}
        if not tables:
            # 엉뚱한 DB(빈 DB)를 가리켜도 "원본 0 = 복원 0"으로 통과하지 않게 막는다
            raise RuntimeError("원본 DB 에 테이블이 없습니다 — compose 파일·DB 이름을 확인하세요")
        result["tables"] = len(tables)
        result["rows"] = sum(v["rows"] for v in tables.values())
        problems = compare(src["fingerprint"], dst["fingerprint"])
        result["status"] = "mismatch" if problems else "ok"
        if problems:
            result["problems"] = problems
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 기록을 남기고 실패 코드로 끝낸다
        result["status"] = "error"
        result["error"] = str(exc)

    result["removed"] = prune(args.backup_dir, args.keep_days, history + [result])
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False) + "\n")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
