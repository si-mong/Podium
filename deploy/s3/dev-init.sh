#!/bin/sh
# 로컬 S3(RustFS)에 버킷을 만들고 CORS 를 건다. 루트 docker-compose.yml 의 s3-init 서비스가 실행한다.
# 서버가 막 뜬 직후엔 요청을 못 받으므로 30초까지 다시 시도한다.
EP=http://s3:9000
BUCKET=podium-videos
i=0
while [ "$i" -lt 30 ]; do
  if aws --endpoint-url "$EP" s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
    # 브라우저가 presigned URL 로 바로 PUT 하려면 CORS 가 있어야 한다.
    aws --endpoint-url "$EP" s3api put-bucket-cors --bucket "$BUCKET" \
      --cors-configuration file:///s3/cors.json || exit 1
    echo "bucket $BUCKET ready"
    exit 0
  fi
  aws --endpoint-url "$EP" s3 mb "s3://$BUCKET" 2>/dev/null
  i=$((i + 1))
  sleep 1
done
echo "bucket $BUCKET 를 만들지 못했습니다" >&2
exit 1
