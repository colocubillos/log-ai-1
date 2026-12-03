import { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { PrimaryButton } from '../../components/PrimaryButton';
import { COLORS } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../lib/api';
import { round1 } from '../../lib/nutrition';
import { computeStreak } from '../../lib/streak';

const GOAL_LABELS: Record<string, string> = {
  lose_weight: 'Lose weight',
  gain_muscle: 'Gain muscle',
  body_recomp: 'Build muscle & lean out',
  maintain: 'Maintain',
  improve_health: 'Improve health',
};

export default function Profile() {
  const router = useRouter();
  const { user, token, logout } = useAuth();
  const [streak, setStreak] = useState<number | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);

  useEffect(() => {
    if (!token) return;
    api
      .getListMeals(token)
      .then((meals) => setStreak(computeStreak(meals)))
      .catch(() => setStreak(null));
  }, [token]);

  const onLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
    } finally {
      setLoggingOut(false);
    }
  };

  if (!user) return null;

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.title}>👤 Profile</Text>

        <View style={styles.card}>
          <Text style={styles.name}>{user.name}</Text>
          <Text style={styles.goal}>{GOAL_LABELS[user.goal] ?? user.goal}</Text>
        </View>

        <View style={styles.streakCard}>
          <Text style={styles.streakValue}>🔥 {streak ?? '—'}</Text>
          <Text style={styles.streakLabel}>day streak</Text>
        </View>

        <View style={styles.card}>
          <Text style={styles.cardTitle}>🎯 Daily targets</Text>
          <StatRow label="🔥 Calories" value={`${user.calorie_goal} kcal`} />
          <StatRow label="🥩 Protein" value={`${user.protein_goal_g} g`} />
          <StatRow label="🌾 Carbs" value={`${user.carbs_goal_g} g`} />
          <StatRow label="🥑 Fats" value={`${user.fats_goal_g} g`} />
        </View>

        <View style={styles.card}>
          <Text style={styles.cardTitle}>About you</Text>
          <StatRow label="Age" value={`${user.age}`} />
          <StatRow label="Weight" value={`${round1(user.weight_kg)} kg`} />
          <StatRow label="Height" value={`${round1(user.height_cm)} cm`} />
          <StatRow label="Sex" value={user.sex === 'male' ? 'Male' : 'Female'} />
        </View>

        <PrimaryButton
          label="Edit profile"
          variant="outline"
          onPress={() => router.push('/edit-profile')}
          style={{ marginTop: 8 }}
        />
        <PrimaryButton
          label="Add necklace"
          variant="outline"
          onPress={() => router.push('/add-necklace')}
          style={{ marginTop: 8 }}
        />
        <PrimaryButton
          label="Connect by Bluetooth"
          variant="outline"
          onPress={() => router.push('/necklace-live')}
          style={{ marginTop: 8 }}
        />
        <PrimaryButton label="Log out" onPress={onLogout} loading={loggingOut} style={styles.logoutButton} />
      </ScrollView>
    </SafeAreaView>
  );
}

function StatRow({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.statRow}>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={styles.statValue}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  content: {
    padding: 20,
    paddingBottom: 60,
    gap: 16,
  },
  title: {
    fontSize: 22,
    fontWeight: '700',
    color: COLORS.text,
  },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 16,
    padding: 18,
  },
  name: {
    fontSize: 20,
    fontWeight: '700',
    color: COLORS.text,
  },
  goal: {
    fontSize: 14,
    color: COLORS.accent,
    fontWeight: '600',
    marginTop: 4,
  },
  streakCard: {
    backgroundColor: COLORS.accentSoft,
    borderRadius: 16,
    padding: 20,
    alignItems: 'center',
  },
  streakValue: {
    fontSize: 36,
    fontWeight: '800',
    color: COLORS.accent,
  },
  streakLabel: {
    fontSize: 13,
    color: COLORS.accent,
    marginTop: 2,
  },
  cardTitle: {
    fontSize: 15,
    fontWeight: '700',
    color: COLORS.text,
    marginBottom: 10,
  },
  statRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    paddingVertical: 6,
  },
  statLabel: {
    color: COLORS.textMuted,
    fontSize: 14,
  },
  statValue: {
    color: COLORS.text,
    fontSize: 14,
    fontWeight: '600',
  },
  logoutButton: {
    backgroundColor: COLORS.danger,
  },
});
