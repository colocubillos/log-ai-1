import io
import random

import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from app.services.image import strip_exif_and_compress, sharpness_score, MAX_DIMENSION


def _make_jpeg_with_exif(size=(2000, 1500)) -> bytes:
    img = Image.new("RGB", size, color=(120, 50, 10))
    exif = Image.Exif()
    exif[271] = "TestMake"  # Make tag
    exif[34853] = {1: "N"}  # GPSInfo IFD
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_strip_exif_and_compress_returns_webp_resized_and_exif_free():
    jpeg_bytes = _make_jpeg_with_exif()

    compressed, width, height = strip_exif_and_compress(jpeg_bytes)

    result_img = Image.open(io.BytesIO(compressed))
    assert result_img.format == "WEBP"
    assert max(result_img.size) <= MAX_DIMENSION
    assert max(width, height) <= MAX_DIMENSION
    assert dict(result_img.getexif()) == {}


def test_strip_exif_and_compress_handles_palette_mode_without_raising():
    pimg = Image.new("P", (100, 80))
    pimg.putpalette([v for v in range(256) for _ in range(3)][:768])
    buf = io.BytesIO()
    pimg.save(buf, "PNG")

    compressed, width, height = strip_exif_and_compress(buf.getvalue())

    result_img = Image.open(io.BytesIO(compressed))
    assert result_img.format == "WEBP"
    assert result_img.mode == "RGB"
    assert (width, height) == (100, 80)


def test_strip_exif_and_compress_applies_orientation_before_stripping():
    # Orientation=6 means "rotate 90 CW to display correctly": a 300x200
    # image tagged this way must come out as 200x300 once the orientation
    # is baked in, and with no EXIF left over afterward.
    img = Image.new("RGB", (300, 200), color=(200, 100, 50))
    exif = Image.Exif()
    exif[274] = 6  # Orientation
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)

    compressed, width, height = strip_exif_and_compress(buf.getvalue())

    result_img = Image.open(io.BytesIO(compressed))
    assert result_img.format == "WEBP"
    assert (width, height) == (200, 300)
    assert result_img.size == (200, 300)
    assert dict(result_img.getexif()) == {}


# --- sharpness_score ---------------------------------------------------------------

def _detailed_image(size=(256, 256)) -> Image.Image:
    """Non-periodic test scene: horizontal gradient, filled circles and
    rectangles of varying gray, plus deterministic pixel noise. Blur must
    lower its Laplacian variance monotonically (a periodic checkerboard is
    a degenerate case that a range-normalized metric can pass by accident)."""
    w, h = size
    img = Image.new("L", size)
    img.putdata([int(x * 255 / (w - 1)) for y in range(h) for x in range(w)])
    draw = ImageDraw.Draw(img)
    rng = random.Random(0)
    for _ in range(12):
        x, y, r = rng.randrange(w), rng.randrange(h), rng.randrange(8, 40)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=rng.randrange(256))
    for _ in range(6):
        x, y = rng.randrange(w - 56), rng.randrange(h - 56)
        draw.rectangle((x, y, x + rng.randrange(10, 50), y + rng.randrange(10, 50)), fill=rng.randrange(256))
    pixels = list(img.get_flattened_data())
    img.putdata([max(0, min(255, v + rng.randint(-12, 12))) for v in pixels])
    return img.convert("RGB")


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _scores_by_blur_radius(img: Image.Image, radii=(0, 1, 2, 4)) -> list[float]:
    return [
        sharpness_score(_png_bytes(img if r == 0 else img.filter(ImageFilter.GaussianBlur(radius=r))))
        for r in radii
    ]


def test_sharpness_score_strictly_decreases_with_blur_radius():
    scores = _scores_by_blur_radius(_detailed_image())

    assert scores[0] > 0
    for sharper, blurrier in zip(scores, scores[1:]):
        assert blurrier < sharper, scores
    assert scores[1] < scores[0] * 0.5  # radius-1 blur is already a clear drop


def test_sharpness_score_blurred_copy_scores_lower_than_original():
    original = _detailed_image()
    blurred = original.filter(ImageFilter.GaussianBlur(radius=6))

    assert sharpness_score(_png_bytes(blurred)) < sharpness_score(_png_bytes(original)) * 0.5


def test_sharpness_score_lower_contrast_scores_lower():
    original = _detailed_image()
    half_contrast = ImageEnhance.Contrast(original).enhance(0.5)

    assert sharpness_score(_png_bytes(half_contrast)) < sharpness_score(_png_bytes(original))


def test_sharpness_score_solid_color_is_zero():
    flat = Image.new("RGB", (300, 200), color=(90, 140, 200))
    assert sharpness_score(_png_bytes(flat)) == pytest.approx(0.0, abs=1e-9)


def test_sharpness_score_garbage_bytes_returns_zero_without_raising():
    assert sharpness_score(b"definitely not an image") == 0.0
    assert sharpness_score(b"") == 0.0


def test_sharpness_score_works_on_the_webp_the_pipeline_stores():
    compressed, _, _ = strip_exif_and_compress(_png_bytes(_detailed_image()))
    assert sharpness_score(compressed) > 0
