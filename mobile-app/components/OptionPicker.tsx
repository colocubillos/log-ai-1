import { StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { COLORS } from '../constants/theme';

export interface Option<T extends string> {
  value: T;
  label: string;
  subtitle?: string;
  emoji?: string;
}

interface OptionPickerProps<T extends string> {
  options: Option<T>[];
  value: T | null;
  onChange: (value: T) => void;
}

export function OptionPicker<T extends string>({ options, value, onChange }: OptionPickerProps<T>) {
  return (
    <View style={styles.list}>
      {options.map((opt) => {
        const selected = opt.value === value;
        return (
          <TouchableOpacity
            key={opt.value}
            style={[styles.option, selected && styles.optionSelected]}
            onPress={() => onChange(opt.value)}
            activeOpacity={0.8}
          >
            {opt.emoji ? <Text style={styles.emoji}>{opt.emoji}</Text> : null}
            <Text style={[styles.label, selected && styles.labelSelected]}>{opt.label}</Text>
            {opt.subtitle ? (
              <Text style={[styles.subtitle, selected && styles.subtitleSelected]}>{opt.subtitle}</Text>
            ) : null}
          </TouchableOpacity>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  list: {
    gap: 10,
  },
  option: {
    borderWidth: 1.5,
    borderColor: COLORS.border,
    borderRadius: 16,
    paddingVertical: 16,
    paddingHorizontal: 18,
  },
  optionSelected: {
    borderColor: COLORS.accent,
    backgroundColor: COLORS.accentSoft,
  },
  emoji: {
    fontSize: 24,
    marginBottom: 6,
  },
  label: {
    fontSize: 16,
    fontWeight: '600',
    color: COLORS.text,
  },
  labelSelected: {
    color: COLORS.text,
  },
  subtitle: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 3,
  },
  subtitleSelected: {
    color: 'COLORS.textMuted',
  },
});
