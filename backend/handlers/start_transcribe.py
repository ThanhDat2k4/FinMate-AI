import os

from botocore.exceptions import ClientError

from common.core import client
from common.media import records, status
from handlers._v5 import media_records, update_job


def lambda_handler(event, context):
    """Khởi tạo Amazon Transcribe Batch cho tệp ghi âm đã đăng ký."""
    bucket = os.environ["BUCKET_NAME"]
    for key, sub, job_id, extension in media_records(event, "voices"):
        name = f"fm__{job_id}"
        match = {"s3Key": key, "sourceType": "VOICE"}
        if not update_job(sub, job_id, "AWAITING_UPLOAD", "PROCESSING", match_fields=match, transcribeJobName=name):
            continue
        try:
            client("transcribe").start_transcription_job(
                TranscriptionJobName=name, LanguageCode="vi-VN", MediaFormat=extension,
                Media={"MediaFileUri": f"s3://{bucket}/{key}"}, OutputBucketName=bucket,
                OutputKey=f"transcripts/{job_id}.json",
            )
        except Exception as error:
            # Tên cố định cho phép giữ job Transcribe đã được tạo trong lần gửi trước.
            if isinstance(error, ClientError) and error.response["Error"]["Code"] == "ConflictException":
                continue
            update_job(sub, job_id, "PROCESSING", "FAILED", match_fields=match, error="INTERNAL")
    for key, sub, timestamp, upload_id, extension, item in records(event, "voice"):
        name = f"{os.environ['TRANSCRIBE_PREFIX']}{sub}__{timestamp}__{upload_id}__{extension}"
        try:
            client("transcribe").start_transcription_job(
                TranscriptionJobName=name, LanguageCode="vi-VN", MediaFormat=extension,
                Media={"MediaFileUri": f"s3://{bucket}/{key}"}, OutputBucketName=bucket,
                OutputKey=f"transcripts/{name}.json",
            )
        except ClientError as error:
            code = error.response["Error"]["Code"]
            if code == "BadRequestException":
                status(item, "FAILED", "Amazon Transcribe không nhận được tệp ghi âm hợp lệ.")
            elif code != "ConflictException":
                raise
