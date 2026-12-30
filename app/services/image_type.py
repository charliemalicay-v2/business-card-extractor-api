"""Identifies an image from its bytes. A client's filename and Content-Type header are not trusted:
a file stored as ``.html`` would later be served as HTML (stored XSS)."""

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)

_MEDIA_TYPES_BY_EXTENSION = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def detect_image_type(data: bytes) -> tuple[str, str] | None:
    """Return (content_type, extension) for a supported image, or None."""
    for signature, content_type, extension in _SIGNATURES:
        if data.startswith(signature):
            return content_type, extension
    return None


def media_type_for_extension(extension: str) -> str:
    return _MEDIA_TYPES_BY_EXTENSION.get(extension.lower(), "application/octet-stream")
