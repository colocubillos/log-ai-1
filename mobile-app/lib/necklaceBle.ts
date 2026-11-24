/**
 * Native transport — placeholder until the app gets a custom build (EAS) with
 * react-native-ble-plx. Expo Go has no Bluetooth module, so on native this only
 * explains that. The web build uses necklaceBle.web.ts (Web Bluetooth / Bluefy).
 */
import { BleUnavailableError, NecklaceConnection, NecklaceHandlers } from './necklaceBle.types';

export * from './necklaceBle.types';

const MESSAGE = 'Bluetooth needs the installed app build. For now, open the web app in Bluefy.';

export function bleSupportMessage(): string | null {
  return MESSAGE;
}

export async function connectNecklace(_h: NecklaceHandlers): Promise<NecklaceConnection> {
  throw new BleUnavailableError(MESSAGE);
}

export function photoUri(_jpeg: Uint8Array): string {
  return '';
}

export function releasePhotoUri(_uri: string) {}

export function photoFormPart(_jpeg: Uint8Array): Blob {
  throw new BleUnavailableError(MESSAGE);
}
