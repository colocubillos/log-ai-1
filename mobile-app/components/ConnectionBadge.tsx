import { StyleSheet, Text, View } from 'react-native';
import { useBle } from '../context/BleContext';
import { COLORS } from '../constants/theme';

export function ConnectionBadge() {
  const { mode, isConnected } = useBle();
  const connected = mode === 'ble' && isConnected;

  return (
    <View style={[styles.badge, connected ? styles.badgeBle : styles.badgeWifi]}>
      <View style={[styles.dot, { backgroundColor: connected ? COLORS.accent : '#9a9a9a' }]} />
      <Text style={[styles.text, { color: connected ? COLORS.accent : '#6b6b6b' }]}>
        {connected ? 'Connected via BLE' : 'WiFi mode'}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    paddingVertical: 5,
    paddingHorizontal: 10,
    borderRadius: 14,
    gap: 6,
  },
  badgeBle: {
    backgroundColor: COLORS.accentSoft,
  },
  badgeWifi: {
    backgroundColor: '#f0f0f0',
  },
  dot: {
    width: 7,
    height: 7,
    borderRadius: 4,
  },
  text: {
    fontSize: 12,
    fontWeight: '600',
  },
});
