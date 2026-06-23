import { useCallback } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { ConnectionBadge } from '../../components/ConnectionBadge';
import { ProgressRing } from '../../components/ProgressRing';
import { MealListItem } from '../../components/MealListItem';
import { COLORS, RING_COLORS } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../lib/api';
import { usePolling } from '../../lib/usePolling';

const REFRESH_MS = 10000;
const WATER_GOAL_ML = 2000;

export default function Dashboard() {
  const { token, user } = useAuth();

  const fetchToday = useCallback(() => {
    if (!token) return Promise.resolve(null);
    return api.getToday(token);
  }, [token]);

  const fetchBattery = useCallback(() => {
    if (!token) return Promise.resolve(null);
    return api.getBattery(token);
  }, [token]);

  const { data: today, refresh: refreshToday } = usePolling(fetchToday, REFRESH_MS, [token]);
  const { data: battery } = usePolling(fetchBattery, REFRESH_MS, [token]);

  const calorieGoal = today?.goals?.calorie_goal ?? user?.calorie_goal ?? 2000;
  const proteinGoal = today?.goals?.protein_goal_g ?? user?.protein_goal_g ?? 1;
  const carbsGoal = today?.goals?.carbs_goal_g ?? user?.carbs_goal_g ?? 1;
  const fatsGoal = today?.goals?.fats_goal_g ?? user?.fats_goal_g ?? 1;
  const waterGoal = today?.goals?.water_goal_ml ?? WATER_GOAL_ML;

  const consumedCalories = today?.total_calories ?? 0;
  const consumedProtein = today?.total_protein_g ?? 0;
  const consumedCarbs = today?.total_carbs_g ?? 0;
  const consumedFats = today?.total_fats_g ?? 0;
  const consumedWater = today?.total_water_ml ?? 0;

  const todayLabel = new Date().toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });

  const meals = today?.meals ?? [];
  const sortedMeals = [...meals].sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime());

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <ScrollView
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refreshToday} tintColor={COLORS.accent} />}
      >
        <View style={styles.header}>
          <View>
            <Text style={styles.greeting}>Hi, {user?.name ?? 'there'}</Text>
            <Text style={styles.date}>{todayLabel}</Text>
          </View>
          <ConnectionBadge />
        </View>

        <View style={styles.bigRingWrap}>
          <ProgressRing size={220} strokeWidth={18} progress={consumedCalories / calorieGoal} color={RING_COLORS.calories}>
            <Text style={styles.bigRingValue}>{Math.round(consumedCalories)}</Text>
            <Text style={styles.bigRingLabel}>of {Math.round(calorieGoal)} cal</Text>
          </ProgressRing>
        </View>

        <View style={styles.smallRingsRow}>
          <MacroRing label="Protein" value={consumedProtein} goal={proteinGoal} color={RING_COLORS.protein} />
          <MacroRing label="Carbs" value={consumedCarbs} goal={carbsGoal} color={RING_COLORS.carbs} />
          <MacroRing label="Fats" value={consumedFats} goal={fatsGoal} color={RING_COLORS.fats} />
        </View>

        <View style={styles.card}>
          <View style={styles.cardHeaderRow}>
            <Text style={styles.cardTitle}>Water</Text>
            <Text style={styles.cardSubtitle}>
              {Math.round(consumedWater)} / {waterGoal} ml
            </Text>
          </View>
          <View style={styles.waterTrack}>
            <View
              style={[
                styles.waterFill,
                { width: `${Math.min((consumedWater / waterGoal) * 100, 100)}%` },
              ]}
            />
          </View>
        </View>

        <View style={styles.card}>
          <View style={styles.cardHeaderRow}>
            <Text style={styles.cardTitle}>Necklace battery</Text>
            <Text style={styles.cardSubtitle}>{battery?.level != null ? `${battery.level}%` : '—'}</Text>
          </View>
          <View style={styles.waterTrack}>
            <View
              style={[
                styles.waterFill,
                { width: `${battery?.level ?? 0}%`, backgroundColor: COLORS.text },
              ]}
            />
          </View>
        </View>

        <View style={styles.mealsSection}>
          <Text style={styles.cardTitle}>Today's meals</Text>
          {sortedMeals.length === 0 ? (
            <Text style={styles.emptyText}>No meals logged yet today.</Text>
          ) : (
            sortedMeals.map((meal) => (
              <MealListItem
                key={meal.timestamp}
                meal={meal}
                photoUri={meal.photo_filename ? api.photoUrl(meal.photo_filename) : undefined}
              />
            ))
          )}
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

function MacroRing({ label, value, goal, color }: { label: string; value: number; goal: number; color: string }) {
  return (
    <View style={styles.macroRingWrap}>
      <ProgressRing size={84} strokeWidth={8} progress={value / goal} color={color}>
        <Text style={styles.macroValue}>{Math.round(value)}g</Text>
      </ProgressRing>
      <Text style={styles.macroLabel}>{label}</Text>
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
    paddingBottom: 40,
    gap: 20,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
  },
  greeting: {
    fontSize: 22,
    fontWeight: '700',
    color: COLORS.text,
  },
  date: {
    fontSize: 14,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  bigRingWrap: {
    alignItems: 'center',
    marginVertical: 10,
  },
  bigRingValue: {
    fontSize: 36,
    fontWeight: '800',
    color: COLORS.text,
  },
  bigRingLabel: {
    fontSize: 13,
    color: COLORS.textMuted,
    marginTop: 4,
  },
  smallRingsRow: {
    flexDirection: 'row',
    justifyContent: 'space-around',
  },
  macroRingWrap: {
    alignItems: 'center',
    gap: 8,
  },
  macroValue: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.text,
  },
  macroLabel: {
    fontSize: 13,
    color: COLORS.textMuted,
  },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 16,
    padding: 16,
  },
  cardHeaderRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginBottom: 10,
  },
  cardTitle: {
    fontSize: 16,
    fontWeight: '700',
    color: COLORS.text,
  },
  cardSubtitle: {
    fontSize: 14,
    color: COLORS.textMuted,
  },
  waterTrack: {
    height: 10,
    borderRadius: 6,
    backgroundColor: COLORS.track,
    overflow: 'hidden',
  },
  waterFill: {
    height: 10,
    borderRadius: 6,
    backgroundColor: '#3da9ff',
  },
  mealsSection: {
    gap: 4,
  },
  emptyText: {
    color: COLORS.textMuted,
    fontSize: 14,
    marginTop: 8,
  },
});
