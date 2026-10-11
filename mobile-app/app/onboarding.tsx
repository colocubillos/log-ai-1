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

const STEP_COUNT = 8;

const HINTS = [
  'We will use it to greet you.',
  'Age helps us estimate how much energy you burn.',
  'Pick the unit you prefer, we convert for you.',
  'Pick the unit you prefer, we convert for you.',
  'Used only for your calorie estimate.',
  'How much do you move in a typical week?',
  'We tune your targets to this.',
  'Here is where we will start. You can change it later.',
];

export default function Onboarding() {
  const router = useRouter();
  const { user, updateProfile } = useAuth();
  const [step, setStep] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState(user?.name ?? '');
  const [age, setAge] = useState('');
  const [weightUnit, setWeightUnit] = useState<'kg' | 'lbs'>('kg');
  const [weightKgInput, setWeightKgInput] = useState('');
  const [weightLbsInput, setWeightLbsInput] = useState('');
  const [heightUnit, setHeightUnit] = useState<'cm' | 'ft'>('cm');
  const [heightCmInput, setHeightCmInput] = useState('');
  const [heightFtInput, setHeightFtInput] = useState('');
  const [heightInInput, setHeightInInput] = useState('');
  const [sex, setSex] = useState<Sex | null>(null);
  const [activityLevel, setActivityLevel] = useState<ActivityLevel | null>(null);
  const [goal, setGoal] = useState<Goal | null>(null);

  const weightKg = useMemo(() => {
    if (weightUnit === 'kg') return parseFloat(weightKgInput);
    return lbsToKg(parseFloat(weightLbsInput));
  }, [weightUnit, weightKgInput, weightLbsInput]);

  const heightCm = useMemo(() => {
    if (heightUnit === 'cm') return parseFloat(heightCmInput);
    return ftInToCm(parseFloat(heightFtInput || '0'), parseFloat(heightInInput || '0'));
  }, [heightUnit, heightCmInput, heightFtInput, heightInInput]);

  const ageNum = parseFloat(age);

  const goals = useMemo(() => {
    if (!sex || !activityLevel || !goal || !weightKg || !heightCm || !ageNum) return null;
    return calculateGoals(sex, weightKg, heightCm, ageNum, activityLevel, goal);
  }, [sex, activityLevel, goal, weightKg, heightCm, ageNum]);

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

  const canContinue = (): boolean => {
    switch (step) {
      case 0:
        return name.trim().length > 0;
      case 1:
        return !!ageNum && ageNum > 0 && ageNum < 120;
      case 2:
        return !!weightKg && weightKg > 0;
      case 3:
        return !!heightCm && heightCm > 0;
      case 4:
        return !!sex;
      case 5:
        return !!activityLevel;
      case 6:
        return !!goal;
      default:
        return true;
    }
  };

  const next = async () => {
    if (step < STEP_COUNT - 1) {
      setStep(step + 1);
      return;
    }
    if (!sex || !activityLevel || !goal || !weightKg || !heightCm || !ageNum) return;
    setError(null);
    setSubmitting(true);
    try {
      await updateProfile({
        display_name: name.trim(),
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

  const back = () => {
    if (step === 0) return;
    setStep(step - 1);
  };

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <View style={styles.column}>
        <View style={styles.progressTrack}>
          <View style={[styles.progressFill, { width: `${((step + 1) / STEP_COUNT) * 100}%` }]} />
        </View>

        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          {step === 0 && (
            <Step index={step} title="What's your name?">
              <TextInput
                style={styles.input}
                value={name}
                onChangeText={setName}
                placeholder="Your name"
                placeholderTextColor="#aaa"
                autoFocus
              />
            </Step>
          )}

          {step === 1 && (
            <Step index={step} title="How old are you?">
              <TextInput
                style={styles.input}
                value={age}
                onChangeText={setAge}
                placeholder="Age"
                placeholderTextColor="#aaa"
                keyboardType="number-pad"
                autoFocus
              />
            </Step>
          )}

          {step === 2 && (
            <Step index={step} title="What's your weight?">
              <UnitToggle
                options={[
                  { value: 'kg', label: 'kg' },
                  { value: 'lbs', label: 'lbs' },
                ]}
                value={weightUnit}
                onChange={onWeightUnitChange}
              />
              <TextInput
                style={[styles.input, { marginTop: 16 }]}
                value={weightUnit === 'kg' ? weightKgInput : weightLbsInput}
                onChangeText={weightUnit === 'kg' ? setWeightKgInput : setWeightLbsInput}
                placeholder={weightUnit === 'kg' ? 'Weight in kg' : 'Weight in lbs'}
                placeholderTextColor="#aaa"
                keyboardType="decimal-pad"
              />
            </Step>
          )}

          {step === 3 && (
            <Step index={step} title="What's your height?">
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
                  style={[styles.input, { marginTop: 16 }]}
                  value={heightCmInput}
                  onChangeText={setHeightCmInput}
                  placeholder="Height in cm"
                  placeholderTextColor="#aaa"
                  keyboardType="decimal-pad"
                />
              ) : (
                <View style={styles.row}>
                  <TextInput
                    style={[styles.input, styles.rowInput]}
                    value={heightFtInput}
                    onChangeText={setHeightFtInput}
                    placeholder="ft"
                    placeholderTextColor="#aaa"
                    keyboardType="number-pad"
                  />
                  <TextInput
                    style={[styles.input, styles.rowInput]}
                    value={heightInInput}
                    onChangeText={setHeightInInput}
                    placeholder="in"
                    placeholderTextColor="#aaa"
                    keyboardType="number-pad"
                  />
                </View>
              )}
            </Step>
          )}

          {step === 4 && (
            <Step index={step} title="Sex">
              <OptionPicker
                options={[
                  { value: 'female', label: 'Female', emoji: '♀️' },
                  { value: 'male', label: 'Male', emoji: '♂️' },
                ]}
                value={sex}
                onChange={setSex}
              />
            </Step>
          )}

          {step === 5 && (
            <Step index={step} title="Activity level">
              <OptionPicker options={ACTIVITY_OPTIONS} value={activityLevel} onChange={setActivityLevel} />
            </Step>
          )}

          {step === 6 && (
            <Step index={step} title="What's your goal?">
              <OptionPicker options={GOAL_OPTIONS} value={goal} onChange={setGoal} />
            </Step>
          )}

          {step === 7 && goals && (
            <Step index={step} title="🎯 Your personalized targets">
              <View style={styles.summaryCard}>
                <SummaryRow label="🔥 Daily calories" value={`${goals.calorieGoal} cal`} />
                <SummaryRow label="🥩 Protein" value={`${goals.proteinGoalG} g`} />
                <SummaryRow label="🌾 Carbs" value={`${goals.carbsGoalG} g`} />
                <SummaryRow label="🥑 Fats" value={`${goals.fatsGoalG} g`} />
                <SummaryRow label="⚙️ BMR" value={`${goals.bmr} cal`} />
                <SummaryRow label="⚡ TDEE" value={`${goals.tdee} cal`} />
              </View>
              <Text style={styles.summaryNote}>
                A quick preview using the Mifflin-St Jeor formula — our AI fine-tunes these for
                your exact goal once you save.
              </Text>
              {error && <Text style={styles.errorText}>{error}</Text>}
            </Step>
          )}
        </ScrollView>

        <View style={styles.footer}>
          {step > 0 && <PrimaryButton label="Back" variant="outline" onPress={back} style={{ flex: 1 }} />}
          <PrimaryButton
            label={step === STEP_COUNT - 1 ? "Let's go 🚀" : 'Next'}
            onPress={next}
            disabled={!canContinue()}
            loading={submitting}
            style={{ flex: 1 }}
          />
        </View>
        </View>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function Step({ index, title, children }: { index: number; title: string; children: React.ReactNode }) {
  return (
    <View>
      <Text style={styles.eyebrow}>{`Step ${index + 1} of ${STEP_COUNT}`}</Text>
      <Text style={styles.title}>{title}</Text>
      <Text style={styles.hint}>{HINTS[index]}</Text>
      {children}
    </View>
  );
}

function SummaryRow({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.summaryRow}>
      <Text style={styles.summaryLabel}>{label}</Text>
      <Text style={styles.summaryValue}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  progressTrack: {
    height: 4,
    backgroundColor: COLORS.track,
    marginHorizontal: 24,
    marginTop: 8,
    borderRadius: 2,
  },
  progressFill: {
    height: 4,
    backgroundColor: COLORS.accent,
    borderRadius: 2,
  },
  content: {
    flexGrow: 1,
    padding: 24,
    justifyContent: 'center',
  },
  column: { flex: 1, width: '100%', maxWidth: 480, alignSelf: 'center' },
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
  },
  summaryCard: {
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: RADIUS.lg,
    padding: SPACE.lg,
    gap: 14,
  },
  summaryRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
  },
  summaryLabel: {
    color: COLORS.textMuted,
    fontSize: 15,
  },
  summaryValue: {
    color: COLORS.text,
    fontSize: 15,
    fontWeight: '700',
  },
  summaryNote: {
    color: COLORS.textMuted,
    fontSize: 13,
    marginTop: 16,
    textAlign: 'center',
  },
  errorText: {
    color: COLORS.danger,
    fontSize: 13,
    marginTop: 12,
    textAlign: 'center',
  },
  footer: {
    flexDirection: 'row',
    gap: 12,
    padding: 24,
  },
});
