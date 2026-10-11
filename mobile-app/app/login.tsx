import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { PrimaryButton } from '../components/PrimaryButton';
import { COLORS, MACRO_SOFT, RADIUS, RING_COLORS, SPACE, TYPE } from '../constants/theme';
import { useAuth } from '../context/AuthContext';

export default function Login() {
  const router = useRouter();
  const { login, signup } = useAuth();
  const [isSignup, setIsSignup] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [focused, setFocused] = useState<'email' | 'password' | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = async () => {
    setError(null);
    setLoading(true);
    try {
      if (isSignup) {
        if (!(await signup(email.trim(), password))) {
          setError('Check your email to confirm your account, then log in.');
          setIsSignup(false);
          return;
        }
      } else {
        await login(email.trim(), password);
      }
      router.replace('/(tabs)');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  const field = (name: 'email' | 'password') => [styles.input, focused === name && styles.inputFocused];

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
          <View style={styles.column}>
            <View style={styles.logo}>
              <Text style={styles.logoEmoji}>🥗</Text>
            </View>
            <Text style={styles.brand}>log.ai</Text>
            <Text style={styles.title}>{isSignup ? 'Create your account' : 'Welcome back'}</Text>
            <Text style={styles.subtitle}>
              {isSignup ? 'Track meals effortlessly, just by eating.' : "Log in to see today's progress."}
            </Text>

            <View style={styles.card}>
              <Text style={styles.label}>Email</Text>
              <TextInput
                style={field('email')}
                value={email}
                onChangeText={setEmail}
                onFocus={() => setFocused('email')}
                onBlur={() => setFocused(null)}
                placeholder="you@example.com"
                placeholderTextColor="#aaa"
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="email-address"
                autoComplete="email"
              />
              <Text style={[styles.label, { marginTop: SPACE.md }]}>Password</Text>
              <TextInput
                style={field('password')}
                value={password}
                onChangeText={setPassword}
                onFocus={() => setFocused('password')}
                onBlur={() => setFocused(null)}
                placeholder="••••••••"
                placeholderTextColor="#aaa"
                secureTextEntry
                autoComplete={isSignup ? 'new-password' : 'password'}
              />

              {error && <Text style={styles.error}>{error}</Text>}

              <PrimaryButton
                label={isSignup ? 'Sign up' : 'Log in'}
                onPress={onSubmit}
                loading={loading}
                disabled={!email.trim() || !password}
                style={{ marginTop: SPACE.lg }}
              />
            </View>

            <Text style={styles.toggle} onPress={() => { setError(null); setIsSignup(!isSignup); }}>
              {isSignup ? 'Have an account? ' : 'New here? '}
              <Text style={styles.toggleLink}>{isSignup ? 'Log in' : 'Sign up'}</Text>
            </Text>

            <View style={styles.pills}>
              {([['Protein', 'protein'], ['Carbs', 'carbs'], ['Fats', 'fats']] as const).map(([label, k]) => (
                <View key={k} style={[styles.pill, { backgroundColor: MACRO_SOFT[k] }]}>
                  <View style={[styles.dot, { backgroundColor: RING_COLORS[k] }]} />
                  <Text style={styles.pillText}>{label}</Text>
                </View>
              ))}
            </View>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.background },
  scroll: { flexGrow: 1, justifyContent: 'center', padding: SPACE.lg },
  column: { width: '100%', maxWidth: 420, alignSelf: 'center' },
  logo: {
    width: 56,
    height: 56,
    borderRadius: RADIUS.md,
    backgroundColor: COLORS.accentSoft,
    alignItems: 'center',
    justifyContent: 'center',
  },
  logoEmoji: { fontSize: 28 },
  brand: { ...TYPE.label, color: COLORS.accent, marginTop: SPACE.md, textTransform: 'uppercase', letterSpacing: 1.2 },
  title: { ...TYPE.h1, color: COLORS.text, marginTop: SPACE.xs },
  subtitle: { ...TYPE.body, color: COLORS.textMuted, marginTop: SPACE.sm, marginBottom: SPACE.lg },
  card: {
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: RADIUS.lg,
    padding: SPACE.lg,
  },
  label: { ...TYPE.label, color: COLORS.text, marginBottom: 6 },
  input: {
    height: 52,
    borderWidth: 1.5,
    borderColor: COLORS.border,
    borderRadius: RADIUS.md,
    paddingHorizontal: SPACE.md,
    fontSize: 16,
    color: COLORS.text,
    backgroundColor: COLORS.background,
  },
  inputFocused: { borderColor: COLORS.accent },
  error: { ...TYPE.caption, color: COLORS.danger, marginTop: SPACE.md },
  toggle: { ...TYPE.body, color: COLORS.textMuted, textAlign: 'center', marginTop: SPACE.lg },
  toggleLink: { color: COLORS.accent, fontWeight: '700' },
  pills: { flexDirection: 'row', justifyContent: 'center', gap: SPACE.sm, marginTop: SPACE.xl },
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: RADIUS.pill,
  },
  dot: { width: 8, height: 8, borderRadius: 4 },
  pillText: { ...TYPE.label, color: COLORS.text },
});
