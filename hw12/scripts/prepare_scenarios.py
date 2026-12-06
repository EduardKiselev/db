#!/usr/bin/env python3
"""Подготовка сценариев 2-6 на стенде (MinIO на localhost:9000).

  python3 scripts/prepare_scenarios.py structure versioning multipart access lifecycle

Каждый шаг идемпотентен: повторный запуск перезаписывает объекты/policy/lifecycle.
"""
import argparse
import json
import os
import sys

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "fixtures")
BUCKET = "docvault"
ENDPOINT = os.environ.get("S3_ENDPOINT", "http://localhost:9000")
API_KEY = "user-12345"
CONTRACT = f"docs/{API_KEY}/originals/contract.pdf"
BIG = f"docs/{API_KEY}/originals/big.pdf"

TAGS_ORIGINAL = "type=original&visibility=private"


def client():
    return boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="ru-central1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def upload_contract(s3, body):
    s3.put_object(
        Bucket=BUCKET,
        Key=CONTRACT,
        Body=body,
        ContentType="application/pdf",
        Metadata={"owner": API_KEY, "filename": "contract.pdf"},
        Tagging=TAGS_ORIGINAL,
    )


def read_fixture(name):
    path = os.path.join(FIXTURES, name)
    if not os.path.exists(path):
        sys.exit(f"нет {path}: выполните scripts/gen_fixtures.sh")
    with open(path, "rb") as f:
        return f.read()


# ---------- 2. Структура и метаданные ----------
def step_structure(s3):
    print("== 2. Структура и метаданные ==")
    upload_contract(s3, read_fixture("contract.pdf"))
    print(f"  загружен {CONTRACT} (owner/filename/content-type + теги)")

    s3.put_object(
        Bucket=BUCKET,
        Key="public/example.txt",
        Body=b"lorem ipsum dolor sit amet, public example file\n",
        ContentType="text/plain",
    )
    print("  загружен public/example.txt")


# ---------- 3. Версионирование ----------
def step_versioning(s3):
    print("== 3. Версионирование ==")
    s3.put_bucket_versioning(
        Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    print("  версионирование включено")

    base = read_fixture("contract.pdf")
    for i in range(1, 4):
        upload_contract(s3, base + f"\n% version {i}\n".encode())
        print(f"  загружена версия {i}")

    s3.delete_object(Bucket=BUCKET, Key=CONTRACT)
    versions = s3.list_object_versions(Bucket=BUCKET, Prefix=CONTRACT)
    markers = [m for m in versions.get("DeleteMarkers", []) if m.get("IsLatest")]
    print(f"  удалён объект, delete marker: {len(markers)}")
    print(f"  версий: {len(versions.get('Versions', []))}")


# ---------- 4. Multipart ----------
def step_multipart(s3, part_size=5 * 1024 * 1024):
    print("== 4. Multipart ==")
    data = read_fixture("big.pdf")
    mpu = s3.create_multipart_upload(
        Bucket=BUCKET,
        Key=BIG,
        ContentType="application/pdf",
        Metadata={"owner": API_KEY, "filename": "big.pdf"},
        Tagging=TAGS_ORIGINAL,
    )
    upload_id = mpu["UploadId"]
    parts = []
    try:
        for number, offset in enumerate(range(0, len(data), part_size), start=1):
            chunk = data[offset:offset + part_size]
            response = s3.upload_part(
                Bucket=BUCKET, Key=BIG, UploadId=upload_id,
                PartNumber=number, Body=chunk,
            )
            parts.append({"ETag": response["ETag"], "PartNumber": number})
            print(f"  часть {number}: {len(chunk)} байт")
        s3.complete_multipart_upload(
            Bucket=BUCKET, Key=BIG, UploadId=upload_id,
            MultipartUpload={"Parts": parts},
        )
    except Exception:
        s3.abort_multipart_upload(Bucket=BUCKET, Key=BIG, UploadId=upload_id)
        raise
    etag = s3.head_object(Bucket=BUCKET, Key=BIG)["ETag"].strip('"')
    print(f"  загружено {len(data)} байт, {len(parts)} частей, ETag={etag}")


# ---------- 5. Presigned + policy ----------
def step_access(s3):
    print("== 5. Presigned + policy ==")
    policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"AWS": ["*"]},
            "Action": ["s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{BUCKET}/public/*"],
        }],
    }
    s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(policy))
    print("  bucket policy: анонимный GetObject только для public/*")

    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": BUCKET, "Key": CONTRACT}, ExpiresIn=3600)
    print(f"  presigned URL (TTL 3600): {url.split('?')[0]}?…X-Amz-Expires=3600")
    open(os.path.join(ROOT, "results", "presigned_url.txt"), "w").write(url + "\n")


# ---------- 6. Lifecycle ----------
def step_lifecycle(s3):
    print("== 6. Lifecycle ==")
    rules = [
        {
            "ID": "ExpireOldVersions",
            "Status": "Enabled",
            "Filter": {"Prefix": "docs/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
        },
        {
            "ID": "TransitionConverted",
            "Status": "Enabled",
            "Filter": {"And": {
                "Prefix": "docs/",
                "Tags": [{"Key": "type", "Value": "converted"}],
            }},
            "Transitions": [{"Days": 1, "StorageClass": "COLD"}],
        },
        {
            # Третье правило: отчёты аналитики живут 30 дней.
            # AbortIncompleteMultipartUpload эта сборка MinIO в lifecycle не принимает.
            "ID": "ExpireAnalytics",
            "Status": "Enabled",
            "Filter": {"Prefix": "analytics/"},
            "Expiration": {"Days": 30},
        },
    ]
    s3.put_bucket_lifecycle_configuration(
        Bucket=BUCKET, LifecycleConfiguration={"Rules": rules})
    print("  применено правил: " + ", ".join(r["ID"] for r in rules))


STEPS = {
    "structure": step_structure,
    "versioning": step_versioning,
    "multipart": step_multipart,
    "access": step_access,
    "lifecycle": step_lifecycle,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("steps", nargs="*", metavar="step")
    args = ap.parse_args()
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    s3 = client()
    chosen = args.steps or list(STEPS)
    for name in chosen:
        if name not in STEPS:
            sys.exit(f"неизвестный шаг: {name}. Доступно: {', '.join(STEPS)}")
        STEPS[name](s3)


if __name__ == "__main__":
    main()