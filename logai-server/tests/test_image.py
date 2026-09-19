import io

from PIL import Image

from app.services.image import strip_exif_and_compress, MAX_DIMENSION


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
