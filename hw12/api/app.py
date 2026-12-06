#!/usr/bin/env python3
"""DocVault REST API (:8000).

Эндпоинты:
  POST /api/v1/documents               - загрузка PDF, ключ docs/{X-API-Key}/originals/{doc_id}.pdf
  GET  /api/v1/documents               - список документов владельца
  GET  /api/v1/documents/{doc_id}/url  - presigned URL на скачивание (TTL 3600)
  POST /api/v1/analytics/rebuild       - CSV-отчёт по всему бакету + S3 Select

Аутентификация: заголовок X-API-Key, [A-Za-z0-9_-]+, он же owner и префикс в S3.
"""
import csv
import io
import os
import re
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from flask import Flask, jsonify, request

BUCKET = os.environ.get("S3_BUCKET", "docvault")
S3_ENDPOINT = os.environ.get("S3_ENDPOINT", "http://localhost:9000")
S3_ACCESS_KEY = os.environ.get("S3_ACCESS_KEY", "minioadmin")
S3_SECRET_KEY = os.environ.get("S3_SECRET_KEY", "minioadmin")
S3_REGION = os.environ.get("S3_REGION", "ru-central1")
PORT = int(os.environ.get("API_PORT", "8000"))
URL_TTL = 3600

API_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
DOC_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

app = Flask(__name__)
s3 = boto3.client(
    "s3",
    endpoint_url=S3_ENDPOINT,
    aws_access_key_id=S3_ACCESS_KEY,
    aws_secret_access_key=S3_SECRET_KEY,
    region_name=S3_REGION,
    config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
)


def owner_key():
    """X-API-Key из заголовка или None, если он отсутствует/невалиден."""
    key = request.headers.get("X-API-Key", "")
    return key if API_KEY_RE.match(key) else None


def unauthorized():
    return jsonify({"error": "UNAUTHORIZED"}), 401


def original_key(api_key, doc_id):
    return f"docs/{api_key}/originals/{doc_id}.pdf"


def is_pdf(file_storage):
    return (
        file_storage is not None
        and file_storage.filename.lower().endswith(".pdf")
        and file_storage.content_type == "application/pdf"
    )


@app.post("/api/v1/documents")
def upload_document():
    api_key = owner_key()
    if not api_key:
        return unauthorized()

    file = request.files.get("file")
    if file is None:
        return jsonify({"error": "NO_FILE"}), 400
    if not is_pdf(file):
        return jsonify({"error": "UNSUPPORTED_FORMAT"}), 415

    doc_id = str(uuid.uuid4())
    key = original_key(api_key, doc_id)
    try:
        s3.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=file.read(),
            ContentType="application/pdf",
            Metadata={"owner": api_key, "filename": file.filename},
            Tagging="type=original&visibility=private",
        )
    except ClientError:
        app.logger.exception("put_object failed")
        return jsonify({"error": "STORAGE_ERROR"}), 502

    return jsonify({"doc_id": doc_id, "filename": file.filename}), 201


@app.get("/api/v1/documents")
def list_documents():
    api_key = owner_key()
    if not api_key:
        return unauthorized()

    prefix = f"docs/{api_key}/originals/"
    documents = []
    try:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
            for obj in page.get("Contents", []):
                head = s3.head_object(Bucket=BUCKET, Key=obj["Key"])
                documents.append({
                    "doc_id": obj["Key"].rsplit("/", 1)[-1].removesuffix(".pdf"),
                    "filename": head.get("Metadata", {}).get("filename", ""),
                    "size": obj["Size"],
                    "uploaded_at": obj["LastModified"].isoformat(),
                })
    except ClientError:
        app.logger.exception("list objects failed")
        return jsonify({"error": "STORAGE_ERROR"}), 502

    documents.sort(key=lambda d: d["uploaded_at"])
    return jsonify({"documents": documents})


@app.get("/api/v1/documents/<doc_id>/url")
def document_url(doc_id):
    api_key = owner_key()
    if not api_key:
        return unauthorized()

    if not DOC_ID_RE.match(doc_id):
        return jsonify({"error": "INVALID_DOC_ID"}), 400

    key = original_key(api_key, doc_id)
    try:
        head = s3.head_object(Bucket=BUCKET, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return jsonify({"error": "NOT_FOUND"}), 404
        app.logger.exception("head_object failed")
        return jsonify({"error": "STORAGE_ERROR"}), 502

    if head.get("Metadata", {}).get("owner") != api_key:
        return jsonify({"error": "FORBIDDEN"}), 403

    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=URL_TTL
    )
    return jsonify({"url": url, "expires_in": URL_TTL})


@app.post("/api/v1/analytics/rebuild")
def analytics_rebuild():
    api_key = owner_key()
    if not api_key:
        return unauthorized()

    rows = []
    try:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                head = s3.head_object(Bucket=BUCKET, Key=key)
                tags = {
                    t["Key"]: t["Value"]
                    for t in s3.get_object_tagging(Bucket=BUCKET, Key=key)["TagSet"]
                }
                rows.append((
                    owner_of(key, head.get("Metadata", {})),
                    tags.get("type", "-"),
                    obj["Size"],
                ))
    except ClientError:
        app.logger.exception("analytics listing failed")
        return jsonify({"error": "STORAGE_ERROR"}), 502

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["owner", "type", "size_bytes"])
    writer.writerows(rows)

    report_key = f"analytics/{datetime.now(timezone.utc):%Y-%m-%d}/audit_report.csv"
    try:
        s3.put_object(
            Bucket=BUCKET,
            Key=report_key,
            Body=buf.getvalue().encode(),
            ContentType="text/csv",
        )
    except ClientError:
        app.logger.exception("report upload failed")
        return jsonify({"error": "STORAGE_ERROR"}), 502

    return jsonify({"status": "ok", "key": report_key})


def owner_of(key, metadata):
    """owner из метаданных объекта или из префикса ключа."""
    if metadata.get("owner"):
        return metadata["owner"]
    parts = key.split("/")
    if parts[0] == "docs" and len(parts) > 1:
        return parts[1]
    return parts[0] if len(parts) > 1 else "-"


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, threaded=True)