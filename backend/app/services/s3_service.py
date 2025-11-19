import boto3
from app.core.config import get_settings
import os
import logging

# Optional certifi import - used as a reliable CA bundle on many systems
try:
    import certifi
    _CERTIFI_BUNDLE = certifi.where()
except Exception:
    _CERTIFI_BUNDLE = None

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
        # if verify=True and certifi is available, use its CA bundle path
        if verify is True and _CERTIFI_BUNDLE:
            verify = _CERTIFI_BUNDLE

    return boto3.client(
        "s3",
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        endpoint_url=settings.S3_ENDPOINT_URL,
        region_name=getattr(settings, "S3_REGION", "ap-southeast-2"),
        verify=False,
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


def download_file(key: str, local_path: str):
    """Download an object from S3 to a local path.

    Args:
        key: S3 object key (e.g. 'videos/<video_id>/input.mp4')
        local_path: local filesystem path to write to
    """
    client = get_s3_client()

    # Ensure destination directory exists
    dest_dir = os.path.dirname(local_path)
    if dest_dir:
        os.makedirs(dest_dir, exist_ok=True)

    try:
        client.download_file(Bucket=settings.S3_BUCKET_NAME, Key=key, Filename=local_path)
        logger.info(f"Downloaded from S3: {key} -> {local_path}")
    except Exception as e:
        logger.error(f"Failed to download from S3: {key}: {e}")
        raise
