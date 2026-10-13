import { useState } from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { useRouter } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { PrimaryButton } from '../components/PrimaryButton';
import { OptionPicker } from '../components/OptionPicker';
import { COLORS } from '../constants/theme';
import { useAuth } from '../context/AuthContext';
import { ActivityLevel, Goal, Sex, round1 } from '../lib/nutrition';

const ACTIVITY_OPTIONS: { value: ActivityLevel; label: string; emoji: string }[] = [
  { value: 'sedentary', label: 'Sedentary', emoji: '🪑' },
  { value: 'light', label: 'Lightly active', emoji: '🚶' },
  { value: 'moderate', label: 'Moderately active', emoji: '🏃' },
  { value: 'active', label: 'Active', emoji: '🏋️' },
  { value: 'very_active', label: 'Very active', emoji: '⚡' },
];

const GOAL_OPTIONS: { value: Goal; label: string; emoji: string }[] = [
  { value: 'lose_weight', label: 'Lose weight', emoji: '🔥' },
  { value: 'gain_muscle', label: 'Gain muscle', emoji: '💪' },
  { value: 'body_recomp', label: 'Build muscle & lean out', emoji: '⚔️' },
  { value: 'maintain', label: 'Maintain', emoji: '⚖️' },
  { value: 'improve_health', label: 'Improve health', emoji: '🌿' },
];

export default function EditProfile() {
  const router = useRouter();
  const { user, updateProfile } = useAuth();
  const [name, setName] = useState(user?.name ?? '');
  const [age, setAge] = useState(String(user?.age ?? ''));
  const [weightKg, setWeightKg] = useState(user?.weight_kg ? String(round1(user.weight_kg)) : '');
  const [heightCm, setHeightCm] = useState(user?.height_cm ? String(round1(user.height_cm)) : '');
  const [sex, setSex] = useState<Sex>((user?.sex as Sex) ?? 'male');
  const [activityLevel, setActivityLevel] = useState<ActivityLevel>(
    (user?.activity_level as ActivityLevel) ?? 'moderate'
  );
  const [goal, setGoal] = useState<Goal>((user?.goal as Goal) ?? 'maintain');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSave = async () => {
    setError(null);
    const inRange = (v: number, [lo, hi]: readonly [number, number]) => v >= lo && v <= hi;
    if (!inRange(Number(age), [13, 120]) || !inRange(Number(weightKg), [30, 300]) || !inRange(Number(heightCm), [100, 250])) {
      setError('Check your details: age 13 to 120, weight 30 to 300 kg, height 100 to 250 cm.');
      return;
    }
    setSaving(true);
    try {
      await updateProfile({
        display_name: name.trim(),
        age: Number(age),
        weight_kg: Number(weightKg),
        height_cm: Number(heightCm),
        sex,
        activity_level: activityLevel,
        goal,
      });
      router.back();
    } catch {
      setError('Could not save changes. Please try again.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.back()}>
          <Ionicons name="close" size={26} color={COLORS.text} />
        </TouchableOpacity>
        <Text style={styles.headerTitle}>Edit profile</Text>
        <View style={{ width: 26 }} />
      </View>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.content}>
          <Field label="Name">
            <TextInput style={styles.input} value={name} onChangeText={setName} />
          </Field>
          <Field label="Age">
            <TextInput style={styles.input} value={age} onChangeText={setAge} keyboardType="number-pad" />
          </Field>
          <Field label="Weight (kg)">
            <TextInput style={styles.input} value={weightKg} onChangeText={setWeightKg} keyboardType="decimal-pad" />
          </Field>
          <Field label="Height (cm)">
            <TextInput style={styles.input} value={heightCm} onChangeText={setHeightCm} keyboardType="decimal-pad" />
          </Field>
          <Field label="Sex">
            <OptionPicker
              options={[
                { value: 'female', label: 'Female', emoji: '♀️' },
                { value: 'male', label: 'Male', emoji: '♂️' },
              ]}
              value={sex}
              onChange={setSex}
            />
          </Field>
          <Field label="Activity level">
            <OptionPicker options={ACTIVITY_OPTIONS} value={activityLevel} onChange={setActivityLevel} />
          </Field>
          <Field label="Goal">
            <OptionPicker options={GOAL_OPTIONS} value={goal} onChange={setGoal} />
          </Field>

          {error && <Text style={styles.error}>{error}</Text>}

          <PrimaryButton label="Save changes" onPress={onSave} loading={saving} style={{ marginTop: 12 }} />
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <View style={styles.field}>
      <Text style={styles.fieldLabel}>{label}</Text>
      {children}
    </View>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 20,
    paddingVertical: 14,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  headerTitle: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.text,
  },
  content: {
    padding: 20,
    gap: 18,
    paddingBottom: 60,
  },
  field: {
    gap: 8,
  },
  fieldLabel: {
    fontSize: 14,
    fontWeight: '600',
    color: COLORS.textMuted,
  },
  input: {
    height: 50,
    borderWidth: 1.5,
    borderColor: COLORS.border,
    borderRadius: 12,
    paddingHorizontal: 14,
    fontSize: 16,
    color: COLORS.text,
  },
  error: {
    color: COLORS.danger,
    fontSize: 14,
  },
});
