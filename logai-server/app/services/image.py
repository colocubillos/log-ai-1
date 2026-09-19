"""Image processing: EXIF stripping, compression, upload to Supabase Storage."""
import io
from PIL import Image, ImageEnhance, ImageOps
from app.core.supabase import get_supabase_client
from app.utils.storage import MEAL_PHOTOS_BUCKET, photo_storage_path


MAX_DIMENSION = 1024
JPEG_QUALITY = 80


def strip_exif_and_compress(image_bytes: bytes) -> tuple[bytes, int, int]:
    """Strip EXIF, resize to max 1024px, compress.
    Returns (compressed_bytes, width, height)."""
    img = Image.open(io.BytesIO(image_bytes))

    # Apply any EXIF orientation before we discard the EXIF payload, so a
    # photo taken sideways/upside-down comes out right-side-up instead of
    # silently keeping the wrong rotation forever.
    img = ImageOps.exif_transpose(img) or img

    # Strip EXIF by re-creating without metadata. convert() always produces
    # a fresh image with no EXIF/info payload, and (unlike putdata() on the
    # raw pixel sequence) handles palette ("P") mode correctly.
    clean = img.convert("RGB")
    clean.info.pop("exif", None)

    # Resize if needed
    w, h = clean.size
    if max(w, h) > MAX_DIMENSION:
        ratio = MAX_DIMENSION / max(w, h)
        clean = clean.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)

    # Enhance for better AI analysis
    clean = ImageEnhance.Sharpness(clean).enhance(1.5)
    clean = ImageEnhance.Contrast(clean).enhance(1.2)

    buf = io.BytesIO()
    clean.save(buf, format="WEBP", quality=JPEG_QUALITY)
    compressed = buf.getvalue()
    final_w, final_h = clean.size
    return compressed, final_w, final_h


def upload_to_storage(user_id: str, photo_id: str, image_bytes: bytes) -> str:
    """Upload compressed image to Supabase Storage. Returns storage path."""
    sb = get_supabase_client()
    path = photo_storage_path(user_id, photo_id)
    sb.storage.from_(MEAL_PHOTOS_BUCKET).upload(
        path,
        image_bytes,
        file_options={"content-type": "image/webp"},
    )
    return path
