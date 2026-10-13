import { useMemo, useState } from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { PrimaryButton } from '../components/PrimaryButton';
import { OptionPicker } from '../components/OptionPicker';
import { UnitToggle } from '../components/UnitToggle';
import { COLORS, RADIUS, SPACE, TYPE } from '../constants/theme';
import { useAuth } from '../context/AuthContext';
import {
  ActivityLevel,
  Goal,
  Sex,
  calculateGoals,
  cmToFtIn,
  ftInToCm,
  kgToLbs,
  lbsToKg,
  round1,
} from '../lib/nutrition';

const ACTIVITY_OPTIONS: { value: ActivityLevel; label: string; subtitle: string; emoji: string }[] = [
  { value: 'sedentary', label: 'Sedentary', subtitle: 'Little or no exercise', emoji: '🪑' },
  { value: 'light', label: 'Lightly active', subtitle: 'Exercise 1-3 days/week', emoji: '🚶' },
  { value: 'moderate', label: 'Moderately active', subtitle: 'Exercise 3-5 days/week', emoji: '🏃' },
  { value: 'active', label: 'Active', subtitle: 'Exercise 6-7 days/week', emoji: '🏋️' },
  { value: 'very_active', label: 'Very active', subtitle: 'Hard exercise daily, physical job', emoji: '⚡' },
];

const GOAL_OPTIONS: { value: Goal; label: string; subtitle: string; emoji: string }[] = [
  { value: 'lose_weight', label: 'Lose weight', subtitle: 'Calorie deficit, preserve muscle', emoji: '🔥' },
  { value: 'gain_muscle', label: 'Gain muscle', subtitle: 'Calorie surplus, high protein', emoji: '💪' },
  { value: 'body_recomp', label: 'Build muscle & lean out', subtitle: 'Modest deficit, high protein — not a surplus', emoji: '⚔️' },
  { value: 'maintain', label: 'Maintain', subtitle: 'Stay at current weight', emoji: '⚖️' },
  { value: 'improve_health', label: 'Improve health', subtitle: 'Balanced nutrition, no deficit', emoji: '🌿' },
];

// US, Liberia and Myanmar use pounds and feet; everyone else starts on kg and cm.
const IMPERIAL = /-(US|LR|MM)\b/.test(Intl.DateTimeFormat().resolvedOptions().locale);

// Sensible human ranges. Same limits the API should enforce (see docs/validation-plan.md).
const RANGE = { age: [13, 120], weightKg: [30, 300], heightCm: [100, 250] } as const;
const inRange = (v: number, [lo, hi]: readonly [number, number]) => Number.isFinite(v) && v >= lo && v <= hi;
const digits = (t: string) => t.replace(/[^0-9.]/g, '').replace(/(\..*)\./g, '$1');

export default function Onboarding() {
  const router = useRouter();
  const { user, updateProfile } = useAuth();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState(user?.name ?? '');
  const [age, setAge] = useState('');
  const [weightUnit, setWeightUnit] = useState<'kg' | 'lbs'>(IMPERIAL ? 'lbs' : 'kg');
  const [weightKgInput, setWeightKgInput] = useState('');
  const [weightLbsInput, setWeightLbsInput] = useState('');
  const [heightUnit, setHeightUnit] = useState<'cm' | 'ft'>(IMPERIAL ? 'ft' : 'cm');
  const [heightCmInput, setHeightCmInput] = useState('');
  const [heightFtInput, setHeightFtInput] = useState('');
  const [heightInInput, setHeightInInput] = useState('');
  const [sex, setSex] = useState<Sex | null>(null);
  const [activityLevel, setActivityLevel] = useState<ActivityLevel | null>(null);
  const [goal, setGoal] = useState<Goal | null>(null);

  const weightKg = useMemo(() => {
    if (weightUnit === 'kg') return parseFloat(weightKgInput);
    return round1(lbsToKg(parseFloat(weightLbsInput)));
  }, [weightUnit, weightKgInput, weightLbsInput]);

  const heightCm = useMemo(() => {
    if (heightUnit === 'cm') return parseFloat(heightCmInput);
    return round1(ftInToCm(parseFloat(heightFtInput || '0'), parseFloat(heightInInput || '0')));
  }, [heightUnit, heightCmInput, heightFtInput, heightInInput]);

  const ageNum = parseFloat(age);
  const ageOk = inRange(ageNum, RANGE.age);
  const weightOk = inRange(weightKg, RANGE.weightKg);
  const heightOk =
    inRange(heightCm, RANGE.heightCm) && (heightUnit === 'cm' || parseFloat(heightInInput || '0') < 12);

  // Errors show after a field is left (or on a failed save), never while typing.
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const touch = (k: string) => setTouched((t) => ({ ...t, [k]: true }));
  const lbs = (kg: number) => Math.round(kgToLbs(kg));
  const weightRange =
    weightUnit === 'kg'
      ? `${RANGE.weightKg[0]}–${RANGE.weightKg[1]} kg`
      : `${lbs(RANGE.weightKg[0])}–${lbs(RANGE.weightKg[1])} lbs`;
  const heightRange =
    heightUnit === 'cm'
      ? `${RANGE.heightCm[0]}–${RANGE.heightCm[1]} cm`
      : `3 ft 4 in – 8 ft 2 in`;

  const goals = useMemo(() => {
    if (!sex || !activityLevel || !goal || !weightOk || !heightOk || !ageOk) return null;
    return calculateGoals(sex, weightKg, heightCm, ageNum, activityLevel, goal);
  }, [sex, activityLevel, goal, weightOk, heightOk, ageOk, weightKg, heightCm, ageNum]);

  const onWeightUnitChange = (unit: 'kg' | 'lbs') => {
    if (unit === weightUnit) return;
    if (unit === 'lbs' && weightKgInput) {
      setWeightLbsInput(kgToLbs(parseFloat(weightKgInput)).toFixed(1));
    } else if (unit === 'kg' && weightLbsInput) {
      setWeightKgInput(lbsToKg(parseFloat(weightLbsInput)).toFixed(1));
    }
    setWeightUnit(unit);
  };

  const onHeightUnitChange = (unit: 'cm' | 'ft') => {
    if (unit === heightUnit) return;
    if (unit === 'ft' && heightCmInput) {
      const { ft, inch } = cmToFtIn(parseFloat(heightCmInput));
      setHeightFtInput(String(ft));
      setHeightInInput(String(inch));
    } else if (unit === 'cm' && (heightFtInput || heightInInput)) {
      setHeightCmInput(
        Math.round(ftInToCm(parseFloat(heightFtInput || '0'), parseFloat(heightInInput || '0'))).toString()
      );
    }
    setHeightUnit(unit);
  };

  const ready = !!goals;

  const save = async () => {
    if (!ready || !sex || !activityLevel || !goal) return;
    setError(null);
    setSubmitting(true);
    try {
      await updateProfile({
        display_name: name.trim() || undefined,
        age: Math.round(ageNum),
        weight_kg: weightKg,
        height_cm: heightCm,
        sex,
        activity_level: activityLevel,
        goal,
      });
      router.replace('/(tabs)');
    } catch {
      setError('Could not save your profile. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <View style={styles.column}>
            <Text style={styles.eyebrow}>Set up</Text>
            <Text style={styles.title}>Let's personalise log.ai</Text>
            <Text style={styles.hint}>One minute. We use this to work out your daily targets.</Text>

            <Section title="About you">
              <Text style={styles.label}>Name (optional)</Text>
              <TextInput
                style={styles.input}
                value={name}
                onChangeText={setName}
                placeholder="Your name"
                placeholderTextColor="#aaa"
              />
              <Text style={[styles.label, styles.gap]}>Age</Text>
              <TextInput
                style={styles.input}
                value={age}
                onChangeText={(t) => setAge(digits(t).split('.')[0])}
                onBlur={() => touch('age')}
                placeholder="Age"
                placeholderTextColor="#aaa"
                keyboardType="number-pad"
              />
              <FieldError show={touched.age && !ageOk} text={`Enter an age between ${RANGE.age[0]} and ${RANGE.age[1]}`} />
              <Text style={[styles.label, styles.gap]}>Sex</Text>
              <OptionPicker
                options={[
                  { value: 'female', label: 'Female', emoji: '♀️' },
                  { value: 'male', label: 'Male', emoji: '♂️' },
                ]}
                value={sex}
                onChange={setSex}
              />
            </Section>

            <Section title="Body">
              <Text style={styles.label}>Weight</Text>
              <UnitToggle
                options={[
                  { value: 'kg', label: 'kg' },
                  { value: 'lbs', label: 'lbs' },
                ]}
                value={weightUnit}
                onChange={onWeightUnitChange}
              />
              <TextInput
                style={[styles.input, { marginTop: 12 }]}
                value={weightUnit === 'kg' ? weightKgInput : weightLbsInput}
                onChangeText={(t) => (weightUnit === 'kg' ? setWeightKgInput : setWeightLbsInput)(digits(t))}
                onBlur={() => touch('weight')}
                placeholder={weightUnit === 'kg' ? 'Weight in kg' : 'Weight in lbs'}
                placeholderTextColor="#aaa"
                keyboardType="decimal-pad"
              />
              <FieldError show={touched.weight && !weightOk} text={`Enter a weight between ${weightRange}`} />
              <Text style={[styles.label, styles.gap]}>Height</Text>
              <UnitToggle
                options={[
                  { value: 'cm', label: 'cm' },
                  { value: 'ft', label: 'ft/in' },
                ]}
                value={heightUnit}
                onChange={onHeightUnitChange}
              />
              {heightUnit === 'cm' ? (
                <TextInput
                  style={[styles.input, { marginTop: 12 }]}
                  value={heightCmInput}
                  onChangeText={(t) => setHeightCmInput(digits(t))}
                  onBlur={() => touch('height')}
                  placeholder="Height in cm"
                  placeholderTextColor="#aaa"
                  keyboardType="decimal-pad"
                />
              ) : (
                <View style={styles.row}>
                  <TextInput
                    style={[styles.input, styles.rowInput]}
                    value={heightFtInput}
                    onChangeText={(t) => setHeightFtInput(digits(t).split('.')[0])}
                    onBlur={() => touch('height')}
                    placeholder="ft"
                    placeholderTextColor="#aaa"
                    keyboardType="number-pad"
                  />
                  <TextInput
                    style={[styles.input, styles.rowInput]}
                    value={heightInInput}
                    onChangeText={(t) => setHeightInInput(digits(t).split('.')[0])}
                    onBlur={() => touch('height')}
                    placeholder="in"
                    placeholderTextColor="#aaa"
                    keyboardType="number-pad"
                  />
                </View>
              )}
              <FieldError show={touched.height && !heightOk} text={`Enter a height between ${heightRange}`} />
            </Section>

            <Section title="Activity level">
              <OptionPicker options={ACTIVITY_OPTIONS} value={activityLevel} onChange={setActivityLevel} />
            </Section>

            <Section title="Your goal">
              <OptionPicker options={GOAL_OPTIONS} value={goal} onChange={setGoal} />
            </Section>
          </View>
        </ScrollView>

        <View style={styles.footerBar}>
          <View style={styles.footerInner}>
            <View style={{ flex: 1 }}>
              {goals ? (
                <>
                  <Text style={styles.previewMain}>{goals.calorieGoal} cal / day</Text>
                  <Text style={styles.previewSub}>
                    P {goals.proteinGoalG} g · C {goals.carbsGoalG} g · F {goals.fatsGoalG} g
                  </Text>
                </>
              ) : (
                <Text style={styles.previewSub}>Fill in the details to see your daily targets</Text>
              )}
              {error && <Text style={styles.errorText}>{error}</Text>}
            </View>
            <PrimaryButton
              label="Save and start"
              onPress={save}
              disabled={!ready}
              loading={submitting}
              style={{ minWidth: 160 }}
            />
          </View>
        </View>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function FieldError({ show, text }: { show?: boolean; text: string }) {
  return show ? <Text style={styles.fieldError}>{text}</Text> : null;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <View style={styles.section}>
      <Text style={styles.sectionTitle}>{title}</Text>
      {children}
    </View>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  content: {
    padding: SPACE.lg,
  },
  column: { width: '100%', maxWidth: 480, alignSelf: 'center' },
  eyebrow: { ...TYPE.label, color: COLORS.accent, textTransform: 'uppercase', letterSpacing: 1.2 },
  title: { ...TYPE.h1, color: COLORS.text, marginTop: SPACE.xs },
  hint: { ...TYPE.body, color: COLORS.textMuted, marginTop: SPACE.sm, marginBottom: SPACE.lg },
  input: {
    height: 56,
    borderWidth: 1.5,
    borderColor: COLORS.border,
    backgroundColor: COLORS.card,
    outlineColor: COLORS.accent,
    borderRadius: RADIUS.md,
    paddingHorizontal: 16,
    fontSize: 17,
    color: COLORS.text,
  },
  row: {
    flexDirection: 'row',
    gap: 12,
    marginTop: 16,
  },
  rowInput: {
    flex: 1,
    minWidth: 0,
  },
  errorText: {
    color: COLORS.danger,
    fontSize: 13,
    marginTop: 12,
    textAlign: 'center',
  },
  fieldError: { ...TYPE.caption, color: COLORS.danger, marginTop: 6 },
  label: { ...TYPE.label, color: COLORS.text, marginBottom: 6 },
  gap: { marginTop: SPACE.md },
  section: {
    backgroundColor: COLORS.background,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: RADIUS.lg,
    padding: SPACE.lg,
    marginBottom: SPACE.md,
  },
  sectionTitle: { ...TYPE.h2, color: COLORS.text, marginBottom: SPACE.md },
  footerBar: { borderTopWidth: 1, borderTopColor: COLORS.border, backgroundColor: COLORS.background },
  footerInner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: SPACE.md,
    padding: SPACE.md,
    width: '100%',
    maxWidth: 480,
    alignSelf: 'center',
  },
  previewMain: { ...TYPE.h2, color: COLORS.text },
  previewSub: { ...TYPE.caption, color: COLORS.textMuted },
});
