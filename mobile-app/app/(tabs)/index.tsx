import { useCallback } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useRouter } from 'expo-router';
import { DeviceStatus } from '../../components/DeviceStatus';
import { ProgressRing } from '../../components/ProgressRing';
import { COLORS, MACRO_SOFT, RING_COLORS } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api, StagingMeal } from '../../lib/api';
import { usePolling } from '../../lib/usePolling';

const REFRESH_MS = 10000;
const WATER_GOAL_ML = 2000;

const mealName = (m: StagingMeal) => m.meal_items.map((i) => i.dish_name).join(', ') || 'Meal';
const mealKcal = (m: StagingMeal) =>
  m.meal_items.length ? m.meal_items.reduce((n, i) => n + (i.calories ?? 0), 0) : m.total_calories ?? 0;

export default function Dashboard() {
  const { token, user } = useAuth();
  const router = useRouter();

  const fetchToday = useCallback(() => {
    if (!token) return Promise.resolve(null);
    return api.getMealsToday(token);
  }, [token]);

  const { data: today, error, refresh: refreshToday } = usePolling(fetchToday, REFRESH_MS, [token]);

  const calorieGoal = today?.goals?.calorie_goal ?? user?.calorie_goal ?? 2000;
  const proteinGoal = today?.goals?.protein_goal_g ?? user?.protein_goal_g ?? 1;
  const carbsGoal = today?.goals?.carb_goal_g ?? user?.carbs_goal_g ?? 1;
  const fatsGoal = today?.goals?.fat_goal_g ?? user?.fats_goal_g ?? 1;
  const waterGoal = today?.goals?.water_goal_ml ?? WATER_GOAL_ML;

  const consumedCalories = today?.total_calories ?? 0;
  const consumedProtein = today?.total_protein_g ?? 0;
  const consumedCarbs = today?.total_carbs_g ?? 0;
  const consumedFats = today?.total_fat_g ?? 0;
  const consumedWater = today?.total_water_ml ?? 0;

  // today.date is the user's local day (YYYY-MM-DD); parse as local noon to avoid a UTC day shift.
  const todayLabel = (today ? new Date(`${today.date}T12:00:00`) : new Date()).toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });

  const meals = today?.meals ?? [];
  const sortedMeals = [...meals].sort((a, b) => new Date(b.started_at).getTime() - new Date(a.started_at).getTime());

  const refreshAll = refreshToday;

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <ScrollView
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refreshAll} tintColor={COLORS.accent} />}
      >
        <View style={styles.header}>
          <View>
            <Text style={styles.greeting}>Hi, {user?.name ?? 'there'} 👋</Text>
            <Text style={styles.date}>{todayLabel}</Text>
            <View style={{ marginTop: 6 }}><DeviceStatus /></View>
          </View>
        </View>

        {error && (
          <View style={styles.errorBox}>
            <Text style={styles.errorText}>Couldn't load today's data. Pull to refresh.</Text>
            <Text style={styles.errorDetail}>{error.message}</Text>
          </View>
        )}

        <View style={styles.card}>
          <Text style={styles.cardTitle}>🔥 Calories today</Text>
          <View style={styles.calRow}>
            <View>
              <Text style={styles.calNum}>{Math.round(consumedCalories)}</Text>
              <Text style={styles.calSub}>of {Math.round(calorieGoal)} kcal goal</Text>
            </View>
            <ProgressRing size={90} strokeWidth={9} progress={consumedCalories / calorieGoal} color={RING_COLORS.calories}>
              <Text style={styles.ringPct}>{Math.round(Math.min(consumedCalories / calorieGoal, 1) * 100)}%</Text>
            </ProgressRing>
          </View>

          <View style={styles.macrosGrid}>
            <MacroRing
              emoji="🥩"
              label="Protein"
              value={consumedProtein}
              goal={proteinGoal}
              color={RING_COLORS.protein}
              trackColor={MACRO_SOFT.protein}
            />
            <MacroRing
              emoji="🌾"
              label="Carbs"
              value={consumedCarbs}
              goal={carbsGoal}
              color={RING_COLORS.carbs}
              trackColor={MACRO_SOFT.carbs}
            />
            <MacroRing
              emoji="🥑"
              label="Fats"
              value={consumedFats}
              goal={fatsGoal}
              color={RING_COLORS.fats}
              trackColor={MACRO_SOFT.fats}
            />
          </View>
        </View>

        <View style={styles.statsGrid}>
          <StatCard emoji="🔥" label="Daily goal" value={`${Math.round(calorieGoal)}`} unit="kcal" />
          <StatCard emoji="🥩" label="Protein goal" value={`${Math.round(proteinGoal)}`} unit="g" />
          <StatCard emoji="🌾" label="Carbs goal" value={`${Math.round(carbsGoal)}`} unit="g" />
          <StatCard emoji="🥑" label="Fats goal" value={`${Math.round(fatsGoal)}`} unit="g" />
        </View>

        <View style={styles.card}>
          <View style={styles.cardHeaderRow}>
            <Text style={styles.cardTitle}>💧 Water</Text>
            <Text style={styles.cardSubtitle}>
              {Math.round(consumedWater)} / {waterGoal} ml
            </Text>
          </View>
          <View style={styles.track}>
            <View style={[styles.trackFill, { width: `${Math.min((consumedWater / waterGoal) * 100, 100)}%`, backgroundColor: '#3da9ff' }]} />
          </View>
        </View>

        <View style={styles.mealsSection}>
          <Text style={styles.cardTitle}>🍽️ Today's meals</Text>
          {sortedMeals.length === 0 ? (
            <Text style={styles.emptyText}>No meals yet today. Meals appear here once your necklace logs one 🍽️</Text>
          ) : (
            sortedMeals.map((meal) => (
              <TouchableOpacity key={meal.id} style={styles.mealRow} activeOpacity={0.7} onPress={() => router.push(`/meal/${meal.id}`)}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.mealName} numberOfLines={1}>{mealName(meal)}</Text>
                  <Text style={styles.mealTime}>
                    {new Date(meal.started_at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}
                    {meal.state === 'active' ? <Text style={styles.live}>  ● Eating now · updating</Text> : null}
                  </Text>
                </View>
                <Text style={styles.mealKcal}>{meal.state === 'active' ? '~' : ''}{Math.round(mealKcal(meal))} kcal</Text>
              </TouchableOpacity>
            ))
          )}
        </View>
      </ScrollView>

      <TouchableOpacity style={styles.fab} onPress={refreshAll} activeOpacity={0.85}>
        <Text style={styles.fabText}>↻</Text>
      </TouchableOpacity>
    </SafeAreaView>
  );
}

function MacroRing({
  emoji,
  label,
  value,
  goal,
  color,
  trackColor,
}: {
  emoji: string;
  label: string;
  value: number;
  goal: number;
  color: string;
  trackColor: string;
}) {
  return (
    <View style={styles.macroBox}>
      <ProgressRing size={56} strokeWidth={5} progress={goal > 0 ? value / goal : 0} color={color} trackColor={trackColor}>
        <Text style={[styles.macroPct, { color }]}>{goal > 0 ? Math.round(Math.min(value / goal, 1) * 100) : 0}%</Text>
      </ProgressRing>
      <Text style={[styles.macroVal, { color }]}>
        {emoji} {Math.round(value)}g
      </Text>
      <Text style={styles.macroName}>{label}</Text>
      <Text style={styles.macroOf}>/ {Math.round(goal)}g</Text>
    </View>
  );
}

function StatCard({ emoji, label, value, unit }: { emoji: string; label: string; value: string; unit: string }) {
  return (
    <View style={styles.statCard}>
      <Text style={styles.statLabel}>
        {emoji} {label}
      </Text>
      <Text style={styles.statValue}>
        {value}
        <Text style={styles.statUnit}> {unit}</Text>
      </Text>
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
    paddingBottom: 100,
    gap: 14,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    marginBottom: 6,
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
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 20,
    padding: 20,
  },
  cardTitle: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.4,
  },
  calRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: 14,
  },
  calNum: {
    fontSize: 44,
    fontWeight: '800',
    color: COLORS.text,
    letterSpacing: -1,
  },
  calSub: {
    fontSize: 13,
    color: COLORS.textMuted,
    marginTop: 4,
  },
  ringPct: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.text,
  },
  macrosGrid: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginTop: 18,
  },
  macroBox: {
    alignItems: 'center',
    flex: 1,
  },
  macroPct: {
    fontSize: 11,
    fontWeight: '700',
  },
  macroVal: {
    fontSize: 14,
    fontWeight: '700',
    marginTop: 8,
  },
  macroName: {
    fontSize: 10,
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.3,
    marginTop: 2,
  },
  macroOf: {
    fontSize: 10,
    color: '#cccccc',
    marginTop: 1,
  },
  statsGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 10,
  },
  statCard: {
    flexBasis: '47%',
    flexGrow: 1,
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    padding: 16,
  },
  statLabel: {
    fontSize: 11,
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.3,
    marginBottom: 4,
  },
  statValue: {
    fontSize: 20,
    fontWeight: '700',
    color: COLORS.text,
  },
  statUnit: {
    fontSize: 12,
    color: COLORS.textMuted,
    fontWeight: '400',
  },
  cardHeaderRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginBottom: 10,
  },
  cardSubtitle: {
    fontSize: 13,
    color: COLORS.textMuted,
    fontWeight: '600',
  },
  track: {
    height: 10,
    borderRadius: 6,
    backgroundColor: COLORS.track,
    overflow: 'hidden',
  },
  trackFill: {
    height: 10,
    borderRadius: 6,
  },
  mealsSection: {
    gap: 4,
  },
  emptyText: {
    color: COLORS.textMuted,
    fontSize: 14,
    marginTop: 8,
    textAlign: 'center',
  },
  errorBox: { backgroundColor: '#fdecee', borderRadius: 14, padding: 14 },
  errorText: { color: COLORS.danger, fontWeight: '700', fontSize: 14 },
  errorDetail: { color: COLORS.textMuted, fontSize: 12, marginTop: 4 },
  mealRow: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: COLORS.card,
    borderRadius: 14,
    padding: 14,
    marginTop: 8,
    gap: 12,
  },
  mealName: { fontSize: 15, fontWeight: '600', color: COLORS.text },
  mealTime: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  live: { fontSize: 12, fontWeight: '700', color: COLORS.accent },
  mealKcal: { fontSize: 15, fontWeight: '700', color: COLORS.text },
  fab: {
    position: 'absolute',
    bottom: 24,
    right: 24,
    width: 52,
    height: 52,
    borderRadius: 26,
    backgroundColor: COLORS.text,
    alignItems: 'center',
    justifyContent: 'center',
    shadowColor: '#000',
    shadowOpacity: 0.15,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 4 },
    elevation: 4,
  },
  fabText: {
    color: '#ffffff',
    fontSize: 22,
    fontWeight: '700',
  },
});
