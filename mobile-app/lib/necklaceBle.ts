/**
 * Native transport (installed app via EAS build): react-native-ble-plx.
 * Not available in Expo Go. The web build uses necklaceBle.web.ts instead.
 * iOS "central" background mode is on (app.json), so photos keep coming with the screen locked.
 */
import { PermissionsAndroid, Platform } from 'react-native';
import { BleManager, Device, State, Subscription } from 'react-native-ble-plx';
import { File, Paths } from 'expo-file-system';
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

let manager: BleManager | null = null;
function getManager(): BleManager {
  if (!manager) {
    try {
      manager = new BleManager();
    } catch {
      throw new BleUnavailableError('Bluetooth needs the installed log.ai app (it does not work in Expo Go).');
    }
  }
  return manager;
}

export function bleSupportMessage(): string | null {
  return null;
}

// ---- base64 <-> bytes (ble-plx speaks base64) ----
const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const B64_LOOKUP = new Uint8Array(128);
for (let i = 0; i < B64.length; i++) B64_LOOKUP[B64.charCodeAt(i)] = i;

function fromBase64(s: string): Uint8Array {
  const clean = s.replace(/=+$/, '');
  const out = new Uint8Array(Math.floor((clean.length * 3) / 4));
  let o = 0;
  for (let i = 0; i < clean.length; i += 4) {
    const a = B64_LOOKUP[clean.charCodeAt(i)];
    const b = B64_LOOKUP[clean.charCodeAt(i + 1)];
    const c = B64_LOOKUP[clean.charCodeAt(i + 2)];
    const d = B64_LOOKUP[clean.charCodeAt(i + 3)];
    out[o++] = (a << 2) | (b >> 4);
    if (i + 2 < clean.length) out[o++] = ((b & 15) << 4) | (c >> 2);
    if (i + 3 < clean.length) out[o++] = ((c & 3) << 6) | d;
  }
  return out;
}

const ON = 'AQ=='; // 0x01
const OFF = 'AA=='; // 0x00

async function ensurePermissions() {
  if (Platform.OS !== 'android') return;
  const api = typeof Platform.Version === 'number' ? Platform.Version : 0;
  const perms =
    api >= 31
      ? [PermissionsAndroid.PERMISSIONS.BLUETOOTH_SCAN, PermissionsAndroid.PERMISSIONS.BLUETOOTH_CONNECT]
      : [PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION];
  const res = await PermissionsAndroid.requestMultiple(perms);
  if (Object.values(res).some((r) => r !== PermissionsAndroid.RESULTS.GRANTED)) {
    throw new Error('log.ai needs Bluetooth permission to find the necklace.');
  }
}

async function waitPoweredOn(m: BleManager) {
  const state = await m.state();
  if (state === State.PoweredOn) return;
  if (state === State.Unauthorized) throw new Error('Allow Bluetooth for log.ai in Settings.');
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      sub.remove();
      reject(new Error('Turn on Bluetooth to connect the necklace.'));
    }, 5000);
    const sub = m.onStateChange((s) => {
      if (s === State.PoweredOn) {
        clearTimeout(timer);
        sub.remove();
        resolve();
      }
    }, true);
  });
}

function scanForNecklace(m: BleManager, timeoutMs = 15000): Promise<Device> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      m.stopDeviceScan();
      reject(new Error('No necklace found. Make sure it is on, has the Bluetooth firmware, and is close by.'));
    }, timeoutMs);
    m.startDeviceScan([SERVICE_UUID], null, (err, device) => {
      if (err) {
        clearTimeout(timer);
        m.stopDeviceScan();
        reject(err);
        return;
      }
      if (device) {
        clearTimeout(timer);
        m.stopDeviceScan();
        resolve(device);
      }
    });
  });
}

export async function connectNecklace(h: NecklaceHandlers): Promise<NecklaceConnection> {
  await ensurePermissions();
  const m = getManager();
  await waitPoweredOn(m);

  const found = await scanForNecklace(m);
  const device = await found.connect({ requestMTU: 247 });
  await device.discoverAllServicesAndCharacteristics();

  const assembler = new FrameAssembler(h.onPhoto, h.onProgress);
  let closedByUs = false;
  const subs: Subscription[] = [];
  const cleanup = () => {
    subs.forEach((s) => s.remove());
    subs.length = 0;
    assembler.reset();
  };

  subs.push(
    device.onDisconnected(() => {
      cleanup();
      if (!closedByUs) h.onDisconnect();
    })
  );
  subs.push(
    device.monitorCharacteristicForService(SERVICE_UUID, CONTROL_UUID, (err, c) => {
      if (!err && c?.value) assembler.header(fromBase64(c.value));
    })
  );
  subs.push(
    device.monitorCharacteristicForService(SERVICE_UUID, DATA_UUID, (err, c) => {
      if (!err && c?.value) assembler.data(fromBase64(c.value));
    })
  );

  const setStreaming = async (on: boolean) => {
    await device.writeCharacteristicWithResponseForService(SERVICE_UUID, CONTROL_UUID, on ? ON : OFF);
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
      cleanup();
      try {
        await device.cancelConnection();
      } catch {}
    },
  };
}

// ---- photos as files (React Native has no Blob-from-bytes) ----
let seq = 0;

export function photoUri(jpeg: Uint8Array): string {
  const file = new File(Paths.cache, `necklace-${Date.now()}-${seq++}.jpg`);
  file.write(jpeg);
  return file.uri;
}

export function releasePhotoUri(uri: string) {
  try {
    new File(uri).delete();
  } catch {}
}

/** The multipart file part for /api/v1/uploads (RN FormData takes {uri, name, type}). */
export function photoFormPart(jpeg: Uint8Array): Blob {
  const uri = photoUri(jpeg);
  // Uploaded files are deleted a minute later; the preview uses its own copy.
  setTimeout(() => releasePhotoUri(uri), 60_000);
  return { uri, name: 'necklace.jpg', type: 'image/jpeg' } as unknown as Blob;
}
