import { useCallback, useEffect, useRef, useState } from 'react';
import { Image, ScrollView, StyleSheet, Switch, Text, TouchableOpacity, View } from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { PrimaryButton } from '../components/PrimaryButton';
import { COLORS } from '../constants/theme';
import { useAuth } from '../context/AuthContext';
import { api } from '../lib/api';
import {
  bleSupportMessage,
  connectNecklace,
  NecklaceConnection,
  photoFormPart,
  photoUri,
  releasePhotoUri,
} from '../lib/necklaceBle';

type Phase = 'idle' | 'connecting' | 'live' | 'paused' | 'lost';
type Answer = 'eating' | 'not-eating' | 'unknown' | 'error' | null;

/** Keeps the phone screen on while streaming (web only; Bluetooth stops if the page sleeps). */
function useWakeLock(active: boolean) {
  useEffect(() => {
    const wl = typeof navigator !== 'undefined' ? (navigator as any).wakeLock : null;
    if (!active || !wl) return;
    let lock: any = null;
    let cancelled = false;
    const take = () =>
      wl
        .request('screen')
        .then((l: any) => {
          if (cancelled) l.release();
          else lock = l;
        })
        .catch(() => {});
    take();
    const onVisible = () => document.visibilityState === 'visible' && take();
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      cancelled = true;
      document.removeEventListener('visibilitychange', onVisible);
      lock?.release?.();
    };
  }, [active]);
}

export default function NecklaceLive() {
  const router = useRouter();
  const { token } = useAuth();
  const [phase, setPhase] = useState<Phase>('idle');
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [received, setReceived] = useState(0);
  const [uploaded, setUploaded] = useState(0);
  const [lastAnswer, setLastAnswer] = useState<Answer>(null);
  const [lastAt, setLastAt] = useState<Date | null>(null);
  const [logMeals, setLogMeals] = useState(true);

  const conn = useRef<NecklaceConnection | null>(null);
  const logRef = useRef(logMeals);
  const tokenRef = useRef(token);
  const uploading = useRef(false);
  const pending = useRef<Uint8Array | null>(null);
  logRef.current = logMeals;
  tokenRef.current = token;

  const unsupported = bleSupportMessage();
  useWakeLock(phase === 'live' || phase === 'paused');

  // One upload at a time; if photos arrive faster, only the newest waits.
  const pump = useCallback(async () => {
    if (uploading.current) return;
    const jpeg = pending.current;
    const t = tokenRef.current;
    if (!jpeg || !t) return;
    pending.current = null;
    uploading.current = true;
    try {
      const r = await api.uploadNecklacePhoto(t, photoFormPart(jpeg));
      setUploaded((n) => n + 1);
      setLastAnswer(r.eating === true ? 'eating' : r.eating === false ? 'not-eating' : 'unknown');
    } catch {
      setLastAnswer('error');
    } finally {
      uploading.current = false;
      if (pending.current) pump();
    }
  }, []);

  const onPhoto = useCallback(
    (jpeg: Uint8Array) => {
      setProgress(null);
      setReceived((n) => n + 1);
      setLastAt(new Date());
      const uri = photoUri(jpeg);
      setPreview((old) => {
        if (old) releasePhotoUri(old);
        return uri;
      });
      if (logRef.current) {
        pending.current = jpeg;
        pump();
      }
    },
    [pump]
  );

  const connect = async () => {
    setError(null);
    setPhase('connecting');
    try {
      conn.current = await connectNecklace({
        onPhoto,
        onProgress: (got, total) => setProgress(total ? got / total : null),
        onDisconnect: () => {
          conn.current = null;
          setProgress(null);
          setPhase('lost');
        },
      });
      setPhase('live');
    } catch (e: any) {
      conn.current = null;
      // The user closing the device picker is not an error worth shouting about.
      const msg = e?.name === 'NotFoundError' ? null : e?.message || 'Could not connect';
      setError(msg);
      setPhase('idle');
    }
  };

  const togglePause = async () => {
    if (!conn.current) return;
    const next = phase !== 'paused';
    try {
      await conn.current.setStreaming(!next);
      setPhase(next ? 'paused' : 'live');
    } catch (e: any) {
      setError(e?.message || 'The necklace did not answer');
    }
  };

  const disconnect = async () => {
    await conn.current?.disconnect();
    conn.current = null;
    setProgress(null);
    setPhase('idle');
  };

  // Leaving the screen closes the Bluetooth link.
  useEffect(() => () => void conn.current?.disconnect(), []);

  const connected = phase === 'live' || phase === 'paused';
  const statusText = {
    idle: 'Not connected',
    connecting: 'Connecting…',
    live: progress !== null ? `Receiving photo… ${Math.round(progress * 100)}%` : 'Connected · waiting for the next photo',
    paused: 'Connected · paused',
    lost: 'Connection lost. Make sure the necklace is on and close by.',
  }[phase];
  const dotColor = connected ? COLORS.accent : phase === 'lost' ? COLORS.danger : '#bbbbbb';

  return (
    <SafeAreaView style={styles.safe}>
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.back()}>
          <Ionicons name="close" size={26} color={COLORS.text} />
        </TouchableOpacity>
        <Text style={styles.headerTitle}>Necklace · Bluetooth</Text>
        <View style={{ width: 26 }} />
      </View>

      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.statusRow}>
          <View style={[styles.dot, { backgroundColor: dotColor }]} />
          <Text style={styles.status}>{statusText}</Text>
        </View>

        <View style={styles.previewBox}>
          {preview ? (
            <Image source={{ uri: preview }} style={styles.preview} resizeMode="cover" />
          ) : (
            <View style={styles.previewEmpty}>
              <Ionicons name="camera-outline" size={36} color="#bbbbbb" />
              <Text style={styles.caption}>The necklace camera’s photos show up here</Text>
            </View>
          )}
          {progress !== null && <View style={[styles.progress, { width: `${Math.round(progress * 100)}%` }]} />}
        </View>

        <View style={styles.stats}>
          <Stat label="Photos" value={String(received)} />
          <Stat label="Uploaded" value={String(uploaded)} />
          <Stat
            label="Eating?"
            value={
              lastAnswer === 'eating' ? 'Yes' : lastAnswer === 'not-eating' ? 'No' : lastAnswer === 'error' ? 'Error' : '—'
            }
          />
        </View>
        {lastAt && <Text style={styles.caption}>Last photo {lastAt.toLocaleTimeString()}</Text>}

        <View style={styles.switchRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.switchLabel}>Log meals</Text>
            <Text style={styles.caption}>Off = camera test only, nothing is uploaded.</Text>
          </View>
          <Switch
            value={logMeals}
            onValueChange={setLogMeals}
            trackColor={{ true: COLORS.accent, false: COLORS.track }}
          />
        </View>

        {unsupported && <Text style={styles.warn}>{unsupported}</Text>}
        {error && <Text style={styles.error}>{error}</Text>}

        {connected ? (
          <>
            <PrimaryButton label={phase === 'paused' ? 'Resume photos' : 'Pause photos'} onPress={togglePause} />
            <PrimaryButton label="Disconnect" variant="outline" onPress={disconnect} />
          </>
        ) : (
          <PrimaryButton
            label={phase === 'lost' ? 'Reconnect' : 'Connect necklace'}
            onPress={connect}
            loading={phase === 'connecting'}
            disabled={!!unsupported}
          />
        )}

        <Text style={styles.body}>
          Needs the Bluetooth firmware (necklace_logai_ble) on the necklace. Keep this screen open: the phone passes each
          photo to log.ai, so no hotspot is needed.
        </Text>
      </ScrollView>
    </SafeAreaView>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.stat}>
      <Text style={styles.statValue}>{value}</Text>
      <Text style={styles.caption}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.background },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 20,
    paddingVertical: 14,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  headerTitle: { fontSize: 17, fontWeight: '700', color: COLORS.text },
  content: { padding: 20, gap: 16, paddingBottom: 60 },
  statusRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  status: { fontSize: 15, fontWeight: '600', color: COLORS.text, flex: 1 },
  previewBox: {
    aspectRatio: 4 / 3,
    borderRadius: 16,
    overflow: 'hidden',
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  preview: { width: '100%', height: '100%' },
  previewEmpty: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 8, padding: 20 },
  progress: { position: 'absolute', left: 0, bottom: 0, height: 4, backgroundColor: COLORS.accent },
  stats: { flexDirection: 'row', gap: 10 },
  stat: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: 12,
    borderRadius: 12,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  statValue: { fontSize: 20, fontWeight: '800', color: COLORS.text },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  switchLabel: { fontSize: 15, fontWeight: '600', color: COLORS.text },
  body: { fontSize: 14, color: COLORS.textMuted, lineHeight: 20 },
  caption: { fontSize: 13, color: COLORS.textMuted, textAlign: 'left' },
  warn: { fontSize: 14, color: '#9a6700', backgroundColor: '#fff8e1', padding: 12, borderRadius: 12, lineHeight: 20 },
  error: { color: COLORS.danger, fontSize: 14 },
});
