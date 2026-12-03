/**
 * Rebuilds JPEG photos from the necklace's BLE stream (necklace_logai_ble firmware).
 *
 * Protocol:
 *   CONTROL notify: 4-byte little-endian uint32 = size of the JPEG about to arrive.
 *   DATA notify:    the JPEG bytes, in order, in <=180-byte chunks.
 * A new header always resets the buffer, so a dropped chunk only loses that one photo.
 */
export class FrameAssembler {
  private buf: Uint8Array | null = null;
  private expected = 0;
  private offset = 0;
  private onPhoto: (jpeg: Uint8Array) => void;
  private onProgress?: (received: number, total: number) => void;

  constructor(onPhoto: (jpeg: Uint8Array) => void, onProgress?: (received: number, total: number) => void) {
    this.onPhoto = onPhoto;
    this.onProgress = onProgress;
  }

  header(bytes: Uint8Array) {
    if (bytes.length < 4) return;
    const size = (bytes[0] | (bytes[1] << 8) | (bytes[2] << 16) | (bytes[3] << 24)) >>> 0;
    // Guard against garbage: QVGA JPEGs are ~8-15 KB, never more than a few hundred KB.
    if (size === 0 || size > 2 * 1024 * 1024) {
      this.buf = null;
      return;
    }
    this.expected = size;
    this.buf = new Uint8Array(size);
    this.offset = 0;
    this.onProgress?.(0, size);
  }

  data(chunk: Uint8Array) {
    if (!this.buf) return;
    if (this.offset + chunk.length > this.expected) {
      // Stray chunk (we missed a header): drop this photo and wait for the next one.
      this.buf = null;
      return;
    }
    this.buf.set(chunk, this.offset);
    this.offset += chunk.length;
    this.onProgress?.(this.offset, this.expected);
    if (this.offset >= this.expected) {
      const jpeg = this.buf;
      this.buf = null;
      this.onPhoto(jpeg);
    }
  }

  reset() {
    this.buf = null;
    this.offset = 0;
    this.expected = 0;
  }
}
