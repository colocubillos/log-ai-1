import { useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { PrimaryButton } from '../components/PrimaryButton';
import { COLORS } from '../constants/theme';
import { useAuth } from '../context/AuthContext';
import { api } from '../lib/api';

export default function AddNecklace() {
  const router = useRouter();
  const { token } = useAuth();
  const [name, setName] = useState('My necklace');
  const [key, setKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const create = async () => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.createDevice(token, name.trim() || 'My necklace');
      setKey(r.device_key);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not create the key');
    } finally {
      setBusy(false);
    }
  };

  // ponytail: web clipboard only; on a phone the key is selectable text
  const copy = async () => {
    try {
      await (globalThis as any).navigator?.clipboard?.writeText(key);
      setCopied(true);
    } catch {}
  };

  return (
    <SafeAreaView style={styles.safe}>
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.back()}>
          <Ionicons name="close" size={26} color={COLORS.text} />
        </TouchableOpacity>
        <Text style={styles.headerTitle}>Add necklace</Text>
        <View style={{ width: 26 }} />
      </View>
      <ScrollView contentContainerStyle={styles.content}>
        {!key ? (
          <>
            <Text style={styles.body}>
              This makes a private key that links one necklace to your account. Meals the necklace sees will show up here.
            </Text>
            <Text style={styles.label}>Name</Text>
            <TextInput style={styles.input} value={name} onChangeText={setName} maxLength={40} />
            {error && <Text style={styles.error}>{error}</Text>}
            <PrimaryButton label="Create necklace key" onPress={create} loading={busy} />
          </>
        ) : (
          <>
            <Text style={styles.body}>Your key is below. It is shown only once, so copy it now.</Text>
            <Text selectable style={styles.key}>{key}</Text>
            <PrimaryButton label={copied ? 'Copied' : 'Copy key'} variant="outline" onPress={copy} />
            <Text style={styles.body}>
              Next: whoever sets up the necklace pastes this key into its settings file and loads it onto the necklace. Do not share it.
            </Text>
            <PrimaryButton label="Done" onPress={() => router.back()} />
          </>
        )}
      </ScrollView>
    </SafeAreaView>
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
  body: { fontSize: 15, color: COLORS.textMuted, lineHeight: 22 },
  label: { fontSize: 13, fontWeight: '600', color: COLORS.textMuted },
  input: {
    height: 48,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    paddingHorizontal: 14,
    fontSize: 16,
    color: COLORS.text,
  },
  key: {
    fontSize: 15,
    fontWeight: '600',
    color: COLORS.text,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    padding: 14,
  },
  error: { color: COLORS.danger, fontSize: 14 },
});
