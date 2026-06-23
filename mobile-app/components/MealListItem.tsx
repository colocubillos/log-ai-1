import { Image, StyleSheet, Text, View } from 'react-native';
import { Meal } from '../lib/api';
import { COLORS } from '../constants/theme';

function formatTime(iso: string) {
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function MealListItem({ meal, photoUri }: { meal: Meal; photoUri?: string }) {
  return (
    <View style={styles.row}>
      {photoUri ? (
        <Image source={{ uri: photoUri }} style={styles.thumb} />
      ) : (
        <View style={[styles.thumb, styles.thumbPlaceholder]} />
      )}
      <View style={styles.info}>
        <Text style={styles.dish} numberOfLines={1}>
          {meal.data.dish_name}
        </Text>
        <Text style={styles.time}>{formatTime(meal.timestamp)}</Text>
      </View>
      <Text style={styles.calories}>{Math.round(meal.data.calories)} cal</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 10,
    gap: 12,
  },
  thumb: {
    width: 48,
    height: 48,
    borderRadius: 10,
  },
  thumbPlaceholder: {
    backgroundColor: COLORS.track,
  },
  info: {
    flex: 1,
  },
  dish: {
    color: COLORS.text,
    fontSize: 15,
    fontWeight: '600',
  },
  time: {
    color: COLORS.textMuted,
    fontSize: 13,
    marginTop: 2,
  },
  calories: {
    color: COLORS.text,
    fontSize: 14,
    fontWeight: '600',
  },
});
