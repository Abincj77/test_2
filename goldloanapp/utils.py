import os
import uuid
import logging

import boto3
from botocore.exceptions import ClientError, BotoCoreError
from django.conf import settings
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from rest_framework import serializers


# ── Allowed File Types ─────────────────────────────────────────────────────────
# Add new categories here to extend support (e.g. videos in the future).

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": [".jpg", ".jpeg"],
    "image/png":  [".png"],
    "image/webp": [".webp"],
    "image/gif":  [".gif"],
}

ALLOWED_DOCUMENT_TYPES = {
    "application/pdf": [".pdf"],
}

# ── Future: Uncomment to enable video support ──────────────────────────────────
# ALLOWED_VIDEO_TYPES = {
#     "video/mp4":       [".mp4"],
#     "video/quicktime": [".mov"],
#     "video/x-msvideo": [".avi"],
#     "video/webm":      [".webm"],
# }

# Merge all allowed types into one lookup dict
ALLOWED_TYPES: dict = {
    **ALLOWED_IMAGE_TYPES,
    **ALLOWED_DOCUMENT_TYPES,
    # **ALLOWED_VIDEO_TYPES,
}

# ── Max File Size by Category (MB) ────────────────────────────────────────────
MAX_SIZE_BY_CATEGORY_MB: dict = {
    "image":       10,   # 10 MB
    "application": 20,   # 20 MB
    # "video":     500,  # 500 MB — future
}

DEFAULT_MAX_SIZE_MB = 10


# ── Validation (shared by both local and S3 paths) ────────────────────────────

def _validate_file(file):
    """
    Validate file type and size.
    Raises ValidationError if invalid.
    """
    content_type: str = getattr(file, "content_type", "")
    original_name: str = getattr(file, "name", "")
    file_ext: str = os.path.splitext(original_name)[1].lower()

    # 1. Validate Content-Type
    if content_type not in ALLOWED_TYPES:
        allowed_exts = sorted({ext for exts in ALLOWED_TYPES.values() for ext in exts})
        raise ValidationError(
            f"File type '{content_type}' is not allowed. "
            f"Accepted types: {', '.join(allowed_exts)}"
        )

    # 2. Validate extension matches content-type
    expected_extensions = ALLOWED_TYPES[content_type]
    if file_ext not in expected_extensions:
        raise ValidationError(
            f"File extension '{file_ext}' does not match the content type '{content_type}'. "
            f"Expected: {', '.join(expected_extensions)}"
        )

    # 3. Validate file size
    file_category = content_type.split("/")[0]
    max_mb = MAX_SIZE_BY_CATEGORY_MB.get(file_category, DEFAULT_MAX_SIZE_MB)
    max_bytes = max_mb * 1024 * 1024

    if file.size > max_bytes:
        actual_mb = file.size / (1024 * 1024)
        raise ValidationError(
            f"File size {actual_mb:.2f} MB exceeds the maximum allowed size of {max_mb} MB "
            f"for '{file_category}' files."
        )

    return file_ext  # return for use in upload functions


# ── S3 Upload ─────────────────────────────────────────────────────────────────

def _upload_to_s3(file, subfolder: str, file_ext: str) -> str:
    """
    Upload file to AWS S3 bucket.
    Returns the full public S3 URL.
    """
    unique_filename = f"{uuid.uuid4().hex}{file_ext}"
    s3_key = f"{subfolder.strip('/')}/{unique_filename}"

    # Build S3 client
    s3_client = boto3.client(
        "s3",
        aws_access_key_id=settings.AWS_S3_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_S3_SECRET_KEY,
        region_name=settings.AWS_S3_REGION_NAME or None,
        endpoint_url=settings.AWS_S3_ENDPOINT_URL or None,  # for custom endpoints (MinIO, etc.)
        use_ssl=getattr(settings, "AWS_S3_USE_SSL", True),
        verify=getattr(settings, "AWS_S3_VERIFY", True),
    )

    bucket = settings.AWS_S3_STORAGE_BUCKET_NAME

    try:
        # Upload the file object directly to S3
        file.seek(0)  # rewind in case file was already partially read
        s3_client.upload_fileobj(
            file,
            bucket,
            s3_key,
            ExtraArgs={
                "ContentType": file.content_type,
            },
        )
    except (ClientError, BotoCoreError) as exc:
        raise ValidationError(f"Failed to upload file to S3: {str(exc)}")

    # Build the public URL
    if settings.AWS_S3_ENDPOINT_URL:
        # Custom S3-compatible endpoint (MinIO, Wasabi, DigitalOcean Spaces, etc.)
        file_url = f"{settings.AWS_S3_ENDPOINT_URL.rstrip('/')}/{bucket}/{s3_key}"
    else:
        # Standard AWS S3 URL
        region = settings.AWS_S3_REGION_NAME
        file_url = f"https://{bucket}.s3.{region}.amazonaws.com/{s3_key}"

    return file_url  # full public URL — store this in DB


# ── Local Upload ──────────────────────────────────────────────────────────────

def _upload_to_local(file, subfolder: str, file_ext: str) -> str:
    """
    Save file to local MEDIA_ROOT.
    Returns the relative path (e.g. 'gold_loan/items/abc123.jpg').
    """
    unique_filename = f"{uuid.uuid4().hex}{file_ext}"

    save_dir = os.path.join(settings.MEDIA_ROOT, subfolder)
    os.makedirs(save_dir, exist_ok=True)

    full_path = os.path.join(save_dir, unique_filename)
    with open(full_path, "wb+") as destination:
        for chunk in file.chunks():
            destination.write(chunk)

    return f"{subfolder.strip('/')}/{unique_filename}"


# ── Main Upload Function ───────────────────────────────────────────────────────

def upload_file(file, subfolder: str = "uploads") -> str:
    """
    Validate and upload a file. Automatically chooses S3 or local storage
    based on the IS_LOCAL setting in .env.

    Args:
        file      : The uploaded file from request.FILES
        subfolder : Folder path inside S3 bucket or MEDIA_ROOT.
                    e.g. "gold_loan/items", "gold_loan/customer_photos"

    Returns:
        str:
            - If IS_LOCAL=True  → relative path  e.g. "gold_loan/items/abc123.jpg"
            - If IS_LOCAL=False → full S3 URL     e.g. "https://bucket.s3.region.amazonaws.com/gold_loan/items/abc123.jpg"

        Store this string directly in the database (GoldLoanItemImage.image, etc.)

    Raises:
        ValidationError: Invalid file type, size exceeded, or S3 upload failure.

    Example:
        url = upload_file(request.FILES['photo'], subfolder="gold_loan/items")
    """

    # Step 1 — Validate file (type + size)
    file_ext = _validate_file(file)

    # Step 2 — Upload to S3 or local based on IS_LOCAL flag
    is_local = getattr(settings, "IS_LOCAL", True)

    if is_local:
        return _upload_to_local(file, subfolder, file_ext)
    else:
        return _upload_to_s3(file, subfolder, file_ext)


# ── Delete File Function ───────────────────────────────────────────────────────

def delete_file(file_path: str) -> bool:
    """
    Delete a file from S3 or local storage.

    Automatically detects whether to delete from S3 or local based on IS_LOCAL.

    Args:
        file_path : The value stored in DB —
                    - Local mode : relative path  e.g. "gold_loan/items/abc123.jpg"
                    - S3 mode    : full S3 URL    e.g. "https://bucket.s3.region.amazonaws.com/gold_loan/items/abc123.jpg"

    Returns:
        bool: True if deleted successfully, False if file not found or error.

    Example:
        delete_file("gold_loan/items/abc123.jpg")
        delete_file("https://bucket.s3.amazonaws.com/gold_loan/items/abc123.jpg")
    """
    if not file_path:
        return False

    is_local = getattr(settings, "IS_LOCAL", True)

    if is_local:
        return _delete_from_local(file_path)
    else:
        return _delete_from_s3(file_path)


def _delete_from_local(relative_path: str) -> bool:
    """Delete file from local MEDIA_ROOT."""
    try:
        full_path = os.path.join(settings.MEDIA_ROOT, relative_path)
        if os.path.isfile(full_path):
            os.remove(full_path)
            logger.info(f"Deleted local file: {full_path}")
            return True
        else:
            logger.warning(f"Local file not found, skipping delete: {full_path}")
            return False
    except Exception as exc:
        logger.error(f"Failed to delete local file '{relative_path}': {exc}")
        return False


def _delete_from_s3(file_url: str) -> bool:
    """
    Delete file from S3 bucket.
    Extracts the S3 key from the full URL.
    """
    try:
        bucket = settings.AWS_S3_STORAGE_BUCKET_NAME
        endpoint = getattr(settings, "AWS_S3_ENDPOINT_URL", None) or ""

        # ── Extract S3 key from the URL ───────────────────────────────────────
        # Standard AWS:  https://bucket.s3.region.amazonaws.com/gold_loan/items/abc.jpg
        #                → key = "gold_loan/items/abc.jpg"
        # Custom endpoint: https://endpoint.com/bucket/gold_loan/items/abc.jpg
        #                → key = "gold_loan/items/abc.jpg"

        if endpoint and file_url.startswith(endpoint):
            # Custom endpoint: strip "https://endpoint.com/bucket/"
            prefix = f"{endpoint.rstrip('/')}/{bucket}/"
            s3_key = file_url[len(prefix):]
        else:
            # Standard AWS: strip "https://bucket.s3.region.amazonaws.com/"
            s3_key = file_url.split(".amazonaws.com/", 1)[-1]

        s3_client = boto3.client(
            "s3",
            aws_access_key_id=settings.AWS_S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_S3_SECRET_KEY,
            region_name=settings.AWS_S3_REGION_NAME or None,
            endpoint_url=endpoint or None,
            use_ssl=getattr(settings, "AWS_S3_USE_SSL", True),
            verify=getattr(settings, "AWS_S3_VERIFY", True),
        )

        s3_client.delete_object(Bucket=bucket, Key=s3_key)
        logger.info(f"Deleted S3 file: s3://{bucket}/{s3_key}")
        return True

    except (ClientError, BotoCoreError) as exc:
        logger.error(f"Failed to delete S3 file '{file_url}': {exc}")
        return False
    except Exception as exc:
        logger.error(f"Unexpected error deleting S3 file '{file_url}': {exc}")
        return False


def format_decimal_test(value):
    """
    Convert decimal values to clean rounded format

    Examples:
        10.000 -> 10
        10.500 -> 10.5
        10.250 -> 10.25
        0.000  -> 0
    """

    # Handle empty values
    if value is None:
        return 0

    # Convert to Decimal
    value = Decimal(str(value))

    # Convert 10.000 -> 10
    if value == value.to_integral():
        return int(value)

    # Convert 10.500 -> 10.5
    return float(value.normalize())



def validate_required_fields(attrs, required_fields):

    for field in required_fields:

        if attrs.get(field) in [None, "", [], {}]:

            raise Exception(f"Please enter your {field}.")

    return attrs