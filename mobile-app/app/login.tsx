import { useState } from 'react';
import { KeyboardAvoidingView, Platform, StyleSheet, Text, TextInput } from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { PrimaryButton } from '../components/PrimaryButton';
import { COLORS } from '../constants/theme';
import { useAuth } from '../context/AuthContext';

export default function Login() {
  const router = useRouter();
  const { login, signup } = useAuth();
  const [isSignup, setIsSignup] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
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

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView style={styles.content} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <Text style={styles.title}>log.ai 🥗</Text>
        <Text style={styles.subtitle}>Log in to see today's progress.</Text>

        <TextInput
          style={styles.input}
          value={email}
          onChangeText={setEmail}
          placeholder="Email"
          placeholderTextColor="#aaa"
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="email-address"
          autoComplete="email"
        />
        <TextInput
          style={[styles.input, { marginTop: 12 }]}
          value={password}
          onChangeText={setPassword}
          placeholder="Password"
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
          style={{ marginTop: 20 }}
        />
        <Text style={styles.toggle} onPress={() => { setError(null); setIsSignup(!isSignup); }}>
          {isSignup ? 'Have an account? Log in' : 'New here? Sign up'}
        </Text>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  content: {
    flex: 1,
    padding: 24,
    justifyContent: 'center',
  },
  title: {
    fontSize: 26,
    fontWeight: '700',
    color: COLORS.text,
  },
  subtitle: {
    fontSize: 15,
    color: COLORS.textMuted,
    marginTop: 6,
    marginBottom: 28,
  },
  input: {
    height: 56,
    borderWidth: 1.5,
    borderColor: COLORS.border,
    borderRadius: 14,
    paddingHorizontal: 16,
    fontSize: 17,
    color: COLORS.text,
  },
  toggle: { color: COLORS.accent, marginTop: 18, textAlign: 'center', fontSize: 15 },
  error: {
    color: COLORS.danger,
    marginTop: 12,
    fontSize: 14,
  },
});
