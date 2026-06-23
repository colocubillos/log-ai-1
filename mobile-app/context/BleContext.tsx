import React, { createContext, useContext, useMemo } from 'react';

export type ConnectionMode = 'ble' | 'wifi';

interface BleContextValue {
  mode: ConnectionMode;
  isConnected: boolean;
}

const BleContext = createContext<BleContextValue | undefined>(undefined);

/**
 * Expo Go has no BLE module, so there is no real `expo-bluetooth` package to use.
 * Real BLE scanning needs `react-native-ble-plx`, which requires a custom dev
 * client (`npx expo run:ios` or an EAS dev-client build) — it cannot run inside
 * the plain Expo Go app. This provider is stubbed to always report WiFi mode so
 * the rest of the app (and the grey "WiFi mode" indicator) works today in Expo Go.
 *
 * To add real BLE later: install react-native-ble-plx, build a dev client, and
 * replace the body of this provider with a scanner that looks for a device
 * named "log.ai", connects, reassembles 512-byte JPEG chunks, and calls
 * api.uploadPhoto() with the result — then flip `mode` to 'ble' once connected.
 */
export function BleProvider({ children }: { children: React.ReactNode }) {
  const value = useMemo<BleContextValue>(() => ({ mode: 'wifi', isConnected: false }), []);
  return <BleContext.Provider value={value}>{children}</BleContext.Provider>;
}

export function useBle() {
  const ctx = useContext(BleContext);
  if (!ctx) throw new Error('useBle must be used within BleProvider');
  return ctx;
}
