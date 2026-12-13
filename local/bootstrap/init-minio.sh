#!/bin/sh
set -eu

until aws --endpoint-url http://minio:9000 s3api list-buckets >/dev/null 2>&1; do
  echo "S3-хранилище ещё запускается..."
  sleep 2
done

aws --endpoint-url http://minio:9000 s3api create-bucket \
  --bucket "$SNAPSHOT_S3_BUCKET" 2>/dev/null || true

echo "S3 готов: бакет $SNAPSHOT_S3_BUCKET создан."