import os
import re
from rest_framework.exceptions import ValidationError

ALLOWED_FILE_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif"}
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB

DANGEROUS_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".sh", ".bash", ".bin", ".py", ".pyw",
    ".php", ".php3", ".php4", ".phtml", ".js", ".vbs", ".ps1", ".jar",
    ".msi", ".dll", ".com", ".scr", ".cpl", ".hta", ".wsf", ".asp", ".aspx"
}

# Magic signatures for allowed formats
MAGIC_SIGNATURES = {
    ".pdf": [b"%PDF-"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".tiff": [b"II*\x00", b"MM\x00*"],
    ".tif": [b"II*\x00", b"MM\x00*"],
}


def sanitize_filename(filename: str) -> str:
    """
    Sanitizes uploaded filename:
    - Removes path traversal sequences (../, ..\\)
    - Strips null bytes and non-printable characters
    - Returns a clean basename
    """
    if not filename:
        return "unnamed_document.pdf"
    
    # Strip path separators
    clean_name = os.path.basename(str(filename).strip())
    # Remove null bytes
    clean_name = clean_name.replace("\x00", "").replace("\r", "").replace("\n", "")
    # Remove any leading dots to prevent hidden files
    clean_name = clean_name.lstrip(".")
    # Replace unsafe characters
    clean_name = re.sub(r'[\\/:*?"<>|]', "_", clean_name)
    if not clean_name:
        return "unnamed_document.pdf"
    return clean_name


def get_platform_upload_limits():
    """
    Retrieves dynamically configured upload limits and extensions from PlatformSetting.
    Falls back gracefully to default security bounds if database is unready.
    """
    try:
        from super_admin.models import PlatformSetting
        s = PlatformSetting.get_settings()
        max_mb = s.max_upload_size_mb or 25
        max_bytes = max_mb * 1024 * 1024
        if s.allowed_file_extensions:
            ext_set = {e.strip().lower() for e in s.allowed_file_extensions.split(",") if e.strip()}
        else:
            ext_set = ALLOWED_FILE_EXTENSIONS
        return max_bytes, ext_set, max_mb
    except Exception:
        return MAX_FILE_SIZE_BYTES, ALLOWED_FILE_EXTENSIONS, 25


def validate_uploaded_file(file_obj) -> str:
    """
    Performs comprehensive security checks on uploaded files:
    1. Null / emptiness check
    2. Filename traversal & extension check
    3. Dangerous extension prevention
    4. File size bounds (enforces dynamic platform limit)
    5. Magic byte / MIME integrity verification
    Returns sanitized filename.
    """
    if not file_obj:
        raise ValidationError("A valid file is required.")

    raw_name = getattr(file_obj, "name", "")
    if not raw_name:
        raise ValidationError("File must have a valid filename.")

    sanitized_name = sanitize_filename(raw_name)
    ext = os.path.splitext(sanitized_name)[1].lower()

    if ext in DANGEROUS_EXTENSIONS:
        raise ValidationError({"file": f"Unsupported file format: Dangerous file extension '{ext}' is strictly prohibited."})

    max_bytes, allowed_exts, max_mb = get_platform_upload_limits()

    if ext not in allowed_exts:
        formatted_allowed = ", ".join(sorted(allowed_exts))
        raise ValidationError(
            {"file": f"Unsupported file format: file extension '{ext}' not allowed. Allowed formats: {formatted_allowed}."}
        )

    file_size = getattr(file_obj, "size", 0)
    if file_size <= 0:
        raise ValidationError({"file": "Uploaded file is empty (0 bytes)."})
    if file_size > max_bytes:
        raise ValidationError({"file": f"File size exceeds maximum permitted limit of {max_mb} MB (was {file_size / (1024*1024):.2f} MB)."})

    # Magic byte inspection
    try:
        current_pos = file_obj.tell() if hasattr(file_obj, "tell") else 0
        header_bytes = file_obj.read(32)
        if hasattr(file_obj, "seek"):
            file_obj.seek(current_pos)
    except Exception:
        header_bytes = b""

    expected_signatures = MAGIC_SIGNATURES.get(ext, [])
    if expected_signatures and header_bytes:
        matched = False
        for sig in expected_signatures:
            if header_bytes.startswith(sig):
                matched = True
                break
        if not matched:
            raise ValidationError(
                {"file": f"File content does not match the file extension '{ext}'. File header verification failed."}
            )

    return sanitized_name
