import { StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { COLORS } from '../constants/theme';

export function UnitToggle<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <View style={styles.track}>
      {options.map((opt) => {
        const selected = opt.value === value;
        return (
          <TouchableOpacity
            key={opt.value}
            style={[styles.pill, selected && styles.pillSelected]}
            onPress={() => onChange(opt.value)}
            activeOpacity={0.8}
          >
            <Text style={[styles.label, selected && styles.labelSelected]}>{opt.label}</Text>
          </TouchableOpacity>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  track: {
    flexDirection: 'row',
    backgroundColor: COLORS.track,
    borderRadius: 12,
    padding: 3,
    alignSelf: 'flex-start',
  },
  pill: {
    paddingVertical: 6,
    paddingHorizontal: 16,
    borderRadius: 10,
  },
  pillSelected: {
    backgroundColor: '#ffffff',
  },
  label: {
    fontSize: 14,
    fontWeight: '600',
    color: COLORS.textMuted,
  },
  labelSelected: {
    color: COLORS.text,
  },
});
