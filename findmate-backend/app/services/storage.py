import io
import uuid
import warnings
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

from app.config import settings

# Allowed Pillow image formats mapped to canonical file extensions and MIME types
ALLOWED_IMAGE_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
    "WEBP": (".webp", "image/webp"),
}

ALLOWED_MIME_TYPES: frozenset[str] = frozenset({"image/jpeg", "image/png", "image/webp"})
CHUNK_SIZE_BYTES: int = 64 * 1024  # 64 KB chunks for bounded async reading

# Safe image dimension and pixel bounds to prevent decompression bombs and memory exhaustion
MAX_IMAGE_WIDTH: int = 8192
MAX_IMAGE_HEIGHT: int = 8192
MAX_IMAGE_PIXELS: int = 25_000_000  # 25 megapixels


def _get_upload_root() -> Path:
    """Resolve and ensure the configured upload root directory exists."""
    upload_dir_raw = getattr(settings, "UPLOAD_DIR", "uploads")
    upload_root = Path(upload_dir_raw).resolve()
    upload_root.mkdir(parents=True, exist_ok=True)
    return upload_root


def _get_max_upload_size() -> int:
    """Retrieve the maximum permitted upload byte size from settings (default 5 MB)."""
    max_size = getattr(settings, "MAX_UPLOAD_SIZE", 5 * 1024 * 1024)
    return int(max_size) if isinstance(max_size, int) and max_size > 0 else 5 * 1024 * 1024


def _resolve_safe_target_path(relative_path: str) -> Path:
    """Resolve a stored relative filename/path inside UPLOAD_DIR and reject path traversal."""
    if not relative_path or not isinstance(relative_path, str):
        raise ValueError("Invalid stored image path.")

    if "\x00" in relative_path:
        raise ValueError("Invalid characters in stored image path.")

    upload_root = _get_upload_root()
    candidate = (upload_root / relative_path).resolve()

    if candidate == upload_root or upload_root not in candidate.parents:
        raise ValueError("Resolved path escapes the configured upload directory.")

    return candidate


async def _read_bounded_bytes(upload_file: UploadFile, max_bytes: int) -> bytes:
    """Read an UploadFile asynchronously up to max_bytes, aborting early if oversized."""
    chunks: list[bytes] = []
    total_read = 0

    while True:
        chunk = await upload_file.read(CHUNK_SIZE_BYTES)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded image exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)

    return b"".join(chunks)


def _validate_and_detect_image_format(raw_bytes: bytes) -> str:
    """Verify actual image integrity and safe dimensions with Pillow, returning the format name."""
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(io.BytesIO(raw_bytes)) as img:
                detected_format = (img.format or "").upper()
                if detected_format not in ALLOWED_IMAGE_FORMATS:
                    raise HTTPException(
                        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                        detail="Unsupported image format. Only JPEG, PNG, and WebP images are allowed.",
                    )

                width, height = img.size
                if (
                    width <= 0
                    or height <= 0
                    or width > MAX_IMAGE_WIDTH
                    or height > MAX_IMAGE_HEIGHT
                    or (width * height) > MAX_IMAGE_PIXELS
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Uploaded image dimensions exceed safe limits.",
                    )

                # verify() checks file headers and structural integrity before pixel decoding
                img.verify()

            # Re-open and decode pixel data to catch truncated or corrupted payloads
            with Image.open(io.BytesIO(raw_bytes)) as img_check:
                img_check.load()
                check_width, check_height = img_check.size
                if (
                    check_width <= 0
                    or check_height <= 0
                    or check_width > MAX_IMAGE_WIDTH
                    or check_height > MAX_IMAGE_HEIGHT
                    or (check_width * check_height) > MAX_IMAGE_PIXELS
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Uploaded image dimensions exceed safe limits.",
                    )
    except HTTPException:
        raise
    except Image.DecompressionBombError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image exceeds safe pixel limits.",
        ) from exc
    except Warning as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image triggered a safety warning and was rejected.",
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or corrupted image file.",
        ) from exc

    return detected_format


async def save_uploaded_image(upload_file: UploadFile) -> str:
    """Validate and store an uploaded image inside UPLOAD_DIR using a random server-side filename.

    Returns the safe relative filename (never an absolute filesystem path) for database storage.
    """
    if upload_file is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No image file provided.",
        )

    target_path: Path | None = None
    file_created = False

    try:
        if upload_file.content_type and upload_file.content_type.lower() not in ALLOWED_MIME_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Unsupported media type. Only JPEG, PNG, and WebP images are allowed.",
            )

        max_size = _get_max_upload_size()
        raw_bytes = await _read_bounded_bytes(upload_file, max_size)

        detected_format = _validate_and_detect_image_format(raw_bytes)
        extension, _ = ALLOWED_IMAGE_FORMATS[detected_format]

        safe_filename = f"{uuid.uuid4().hex}{extension}"
        target_path = _resolve_safe_target_path(safe_filename)

        with target_path.open("xb") as file_obj:
            file_created = True
            file_obj.write(raw_bytes)

        return safe_filename
    except HTTPException:
        if file_created and target_path is not None:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    except (OSError, ValueError) as exc:
        if file_created and target_path is not None:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to store uploaded image. Please try again.",
        ) from exc
    finally:
        try:
            await upload_file.close()
        except Exception:
            pass


def delete_stored_image(stored_path: str | None) -> bool:
    """Safely delete a stored image inside UPLOAD_DIR without exposing filesystem errors.

    Returns True if a file was deleted, False if missing or invalid.
    """
    if not stored_path:
        return False

    try:
        target_path = _resolve_safe_target_path(stored_path)
        if target_path.is_file():
            target_path.unlink(missing_ok=True)
            return True
    except (OSError, ValueError):
        return False

    return False