import { useCallback } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { COLORS } from '../constants/theme';
import { useAuth } from '../context/AuthContext';
import { api } from '../lib/api';
import { usePolling } from '../lib/usePolling';

const REFRESH_MS = 30000;
const RECENT_MIN = 15; // the necklace uploads while worn; a quarter hour of silence is "idle"

function ago(min: number) {
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  if (min < 48 * 60) return `${Math.floor(min / 60)} h ago`;
  return `${Math.floor(min / 1440)} d ago`;
}

// Status comes only from the last upload time: no pairing or battery data exists.
export function DeviceStatus() {
  const { token } = useAuth();
  const { data, error } = usePolling(
    useCallback(async () => (token ? api.getLastUpload(token) : null), [token]),
    REFRESH_MS,
    [token],
  );

  let label = 'Checking…';
  let tone: 'ok' | 'idle' | 'bad' = 'idle';
  if (error && !data) {
    label = 'Status unknown';
    tone = 'bad';
  } else if (data) {
    if (!data.last_upload_at) {
      label = 'No uploads yet';
    } else {
      const min = Math.max(0, Math.floor((Date.now() - new Date(data.last_upload_at).getTime()) / 60000));
      tone = min < RECENT_MIN ? 'ok' : 'idle';
      label = `Last upload ${ago(min)}`;
    }
  }
  const color = tone === 'ok' ? COLORS.accent : tone === 'bad' ? COLORS.danger : COLORS.textMuted;

  return (
    <View style={[styles.badge, tone === 'ok' && styles.badgeOk]}>
      <View style={[styles.dot, { backgroundColor: color }]} />
      <Text style={[styles.text, { color }]}>{label}</Text>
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
    backgroundColor: '#f0f0f0',
  },
  badgeOk: { backgroundColor: COLORS.accentSoft },
  dot: { width: 7, height: 7, borderRadius: 4 },
  text: { fontSize: 12, fontWeight: '600' },
});
