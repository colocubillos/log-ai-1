"""Image processing: EXIF stripping, compression, upload to Supabase Storage."""
import io
import statistics
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from app.core.supabase import get_supabase_client
from app.utils.storage import MEAL_PHOTOS_BUCKET, photo_storage_path


MAX_DIMENSION = 1024
JPEG_QUALITY = 80
SHARPNESS_THUMBNAIL_PX = 256
# 3x3 Laplacian kernel; variance of its response is a standard blur metric.
_LAPLACIAN = ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1)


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


def sharpness_score(image_bytes: bytes) -> float:
    """Variance of the Laplacian on a 256px grayscale thumbnail: higher means
    sharper, ~0 for a flat image. Returns 0.0 for anything Pillow cannot
    decode so a corrupt frame is treated as maximally blurry, never raised."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        gray = ImageOps.exif_transpose(img) or img
        gray = gray.convert("L")
        gray.thumbnail((SHARPNESS_THUMBNAIL_PX, SHARPNESS_THUMBNAIL_PX))
        # Convert to 32-bit signed ints so the Laplacian keeps negative
        # responses instead of clipping them to 0 in 8-bit "L" mode.
        lap = gray.convert("I").filter(_LAPLACIAN)
        # Pillow leaves the 1px border unfiltered (raw pixel values), which
        # would give a flat image a spurious non-zero variance; crop it off.
        w, h = lap.size
        if w <= 2 or h <= 2:
            return 0.0
        lap = lap.crop((1, 1, w - 1, h - 1))
        # Population variance of the raw Laplacian values. (ImageStat.var on
        # an "I" image is the variance of a 256-bin histogram scaled to the
        # image's own extrema, which normalizes blur away — never use it.)
        # get_flattened_data replaces getdata (deprecated in Pillow 12).
        pixels = getattr(lap, "get_flattened_data", lap.getdata)()
        variance = statistics.pvariance(pixels)
        return float(max(0.0, variance))
    except Exception:
        return 0.0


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
