import boto3
from app.core.config import get_settings
import os
import logging

settings = get_settings()
logger = logging.getLogger("s3_service")


def get_s3_client():
    # boto3 accepts `verify` which can be a bool or a path to a CA bundle file.
    verify = True
    if getattr(settings, "S3_CA_BUNDLE", None):
        verify = settings.S3_CA_BUNDLE
    else:
        # allow explicit False/True string values from env
        s3_verify = getattr(settings, "S3_VERIFY", True)
        if isinstance(s3_verify, str):
            if s3_verify.lower() in ("false", "0", "no"):
                verify = False
            else:
                verify = True
        else:
            verify = bool(s3_verify)

    return boto3.client(
        "s3",
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        endpoint_url=settings.S3_ENDPOINT_URL,
        region_name="ap-southeast-2",
        verify=verify,
    )


def upload_file(local_path: str, key: str):
    client = get_s3_client()

    if not os.path.exists(local_path):
        raise FileNotFoundError(f"Local file not found: {local_path}")

    try:
        client.upload_file(Filename=local_path, Bucket=settings.S3_BUCKET_NAME, Key=key)
        logger.info(f"Uploaded to S3: {key}")
    except Exception as e:
        logger.error(f"Failed to upload to S3: {e}")
        raise

    url = client.generate_presigned_url(
        "get_object",
        Params={"Bucket": settings.S3_BUCKET_NAME, "Key": key},
        ExpiresIn=3600
    )

    return url
