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
  const [code, setCode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const create = async () => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.createClaimCode(token, name.trim() || 'My necklace');
      setCode(r.code);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not create the code');
    } finally {
      setBusy(false);
    }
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
        {!code ? (
          <>
            <Text style={styles.body}>
              This makes a setup code that links one necklace to your account. Meals the necklace sees will show up here.
            </Text>
            <Text style={styles.label}>Name</Text>
            <TextInput style={styles.input} value={name} onChangeText={setName} maxLength={40} />
            {error && <Text style={styles.error}>{error}</Text>}
            <PrimaryButton label="Get setup code" onPress={create} loading={busy} />
          </>
        ) : (
          <>
            <Text style={styles.body}>Your setup code is below. It works once and expires in 10 minutes.</Text>
            <Text selectable style={styles.key}>{code}</Text>
            <Text style={styles.body}>
              1. Power on the necklace.{'\n'}
              2. On your phone, open WiFi settings and join the network called LogAI-Setup.{'\n'}
              3. A setup page opens. Pick your home WiFi, type its password and this code, then tap Connect.{'\n'}
              Your phone has no internet while joined to LogAI-Setup, so remember the code first.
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
    fontSize: 32,
    fontWeight: '800',
    letterSpacing: 6,
    textAlign: 'center',
    color: COLORS.text,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 12,
    padding: 14,
  },
  error: { color: COLORS.danger, fontSize: 14 },
});
