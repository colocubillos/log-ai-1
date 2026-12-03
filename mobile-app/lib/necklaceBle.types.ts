// BLE identifiers from necklace_logai_ble/necklace_logai_ble.ino
export const SERVICE_UUID = '4a8f0001-2c3d-4e5f-8a9b-1c2d3e4f5a6b';
export const CONTROL_UUID = '4a8f0002-2c3d-4e5f-8a9b-1c2d3e4f5a6b'; // NOTIFY + WRITE
export const DATA_UUID = '4a8f0003-2c3d-4e5f-8a9b-1c2d3e4f5a6b'; // NOTIFY

export interface NecklaceHandlers {
  onPhoto: (jpeg: Uint8Array) => void;
  onProgress?: (received: number, total: number) => void;
  onDisconnect: () => void;
}

export interface NecklaceConnection {
  name: string;
  /** Ask the necklace to stream photos (true) or pause (false). */
  setStreaming: (on: boolean) => Promise<void>;
  disconnect: () => Promise<void>;
}

export class BleUnavailableError extends Error {}
