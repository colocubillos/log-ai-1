/**
 * Web Bluetooth transport. Works in Chrome (desktop/Android) and, on iPhone, in the
 * Bluefy browser — Safari has no Web Bluetooth. The native app uses necklaceBle.ts.
 */
import { FrameAssembler } from './frameAssembler';
import {
  BleUnavailableError,
  CONTROL_UUID,
  DATA_UUID,
  NecklaceConnection,
  NecklaceHandlers,
  SERVICE_UUID,
} from './necklaceBle.types';

export * from './necklaceBle.types';

export function bleSupportMessage(): string | null {
  const nav = typeof navigator !== 'undefined' ? (navigator as any) : null;
  if (nav?.bluetooth) return null;
  const iOS = typeof navigator !== 'undefined' && /iPhone|iPad|iPod/.test(navigator.userAgent);
  return iOS
    ? 'Safari can’t use Bluetooth. Open this page in the Bluefy browser (free on the App Store).'
    : 'This browser can’t use Bluetooth. Use Chrome, or Bluefy on iPhone.';
}

const bytesOf = (v: DataView) => new Uint8Array(v.buffer, v.byteOffset, v.byteLength);

export async function connectNecklace(h: NecklaceHandlers): Promise<NecklaceConnection> {
  const bluetooth = (navigator as any).bluetooth;
  if (!bluetooth) throw new BleUnavailableError(bleSupportMessage() ?? 'Bluetooth unavailable');

  // Must be called from a tap (browser rule): this opens the device picker.
  const device = await bluetooth.requestDevice({
    filters: [{ services: [SERVICE_UUID] }, { name: 'log.ai' }],
    optionalServices: [SERVICE_UUID],
  });

  const assembler = new FrameAssembler(h.onPhoto, h.onProgress);
  let closedByUs = false;
  device.addEventListener('gattserverdisconnected', () => {
    assembler.reset();
    if (!closedByUs) h.onDisconnect();
  });

  const server = await device.gatt.connect();
  const service = await server.getPrimaryService(SERVICE_UUID);
  const control = await service.getCharacteristic(CONTROL_UUID);
  const data = await service.getCharacteristic(DATA_UUID);

  control.addEventListener('characteristicvaluechanged', (e: any) => assembler.header(bytesOf(e.target.value)));
  data.addEventListener('characteristicvaluechanged', (e: any) => assembler.data(bytesOf(e.target.value)));
  await control.startNotifications();
  await data.startNotifications();

  const setStreaming = async (on: boolean) => {
    await control.writeValue(Uint8Array.of(on ? 0x01 : 0x00));
  };
  await setStreaming(true);

  return {
    name: device.name || 'log.ai',
    setStreaming,
    disconnect: async () => {
      closedByUs = true;
      try {
        await setStreaming(false);
      } catch {}
      device.gatt.disconnect();
    },
  };
}

/** JPEG bytes -> something the screen can show in <Image source={{ uri }}>. */
export function photoUri(jpeg: Uint8Array): string {
  return URL.createObjectURL(new Blob([jpeg as BlobPart], { type: 'image/jpeg' }));
}

export function releasePhotoUri(uri: string) {
  URL.revokeObjectURL(uri);
}

/** The multipart file part for /api/v1/uploads. */
export function photoFormPart(jpeg: Uint8Array): Blob {
  return new Blob([jpeg as BlobPart], { type: 'image/jpeg' });
}
