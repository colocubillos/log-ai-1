import { useState } from 'react';
import { Image, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { Meal } from '../lib/api';
import { COLORS } from '../constants/theme';

function formatTime(iso: string) {
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function ExpandableMealCard({ meal, photoUri }: { meal: Meal; photoUri?: string }) {
  const [open, setOpen] = useState(false);
  const d = meal.data;
  const portionTag = d.portion_size ? ` · ${d.portion_size}` : '';

  return (
    <View style={styles.card}>
      <TouchableOpacity style={styles.main} onPress={() => setOpen(!open)} activeOpacity={0.85}>
        {photoUri ? (
          <Image source={{ uri: photoUri }} style={styles.thumb} />
        ) : (
          <View style={[styles.thumb, styles.thumbPlaceholder]}>
            <Text style={styles.thumbEmoji}>🍽️</Text>
          </View>
        )}
        <View style={styles.info}>
          <Text style={styles.dish} numberOfLines={1}>
            {d.dish_name}
          </Text>
          <Text style={styles.time} numberOfLines={1}>
            {formatTime(meal.timestamp)}
            {portionTag}
          </Text>
        </View>
        <View style={styles.badge}>
          <Text style={styles.badgeText}>{Math.round(d.calories)} cal</Text>
        </View>
      </TouchableOpacity>

      {open && (
        <View style={styles.expandGrid}>
          <ExpandItem emoji="🥩" value={`${Math.round(d.protein_g)}g`} label="Protein" color={COLORS.text} />
          <ExpandItem emoji="🌾" value={`${Math.round(d.carbs_g)}g`} label="Carbs" color={COLORS.text} />
          <ExpandItem emoji="🥑" value={`${Math.round(d.fats_g)}g`} label="Fats" color={COLORS.text} />
          <ExpandItem emoji="🌿" value={`${Math.round(d.fiber_g)}g`} label="Fiber" />
          <ExpandItem emoji="🍬" value={`${Math.round(d.sugar_g)}g`} label="Sugar" />
          <ExpandItem emoji="🧂" value={`${Math.round(d.sodium_mg)}mg`} label="Sodium" />
        </View>
      )}
    </View>
  );
}

function ExpandItem({ emoji, value, label, color }: { emoji: string; value: string; label: string; color?: string }) {
  return (
    <View style={styles.expandItem}>
      <Text style={styles.expandEmoji}>{emoji}</Text>
      <Text style={[styles.expandValue, color ? { color } : null]}>{value}</Text>
      <Text style={styles.expandLabel}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 16,
    marginBottom: 10,
    overflow: 'hidden',
  },
  main: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    padding: 12,
  },
  thumb: {
    width: 64,
    height: 64,
    borderRadius: 12,
  },
  thumbPlaceholder: {
    backgroundColor: COLORS.track,
    alignItems: 'center',
    justifyContent: 'center',
  },
  thumbEmoji: {
    fontSize: 26,
  },
  info: {
    flex: 1,
  },
  dish: {
    fontSize: 15,
    fontWeight: '700',
    color: COLORS.text,
    textTransform: 'capitalize',
  },
  time: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  badge: {
    backgroundColor: '#ffffff',
    borderRadius: 10,
    paddingVertical: 6,
    paddingHorizontal: 10,
  },
  badgeText: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.text,
  },
  expandGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    paddingHorizontal: 12,
    paddingBottom: 12,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: '#f0f0f0',
  },
  expandItem: {
    flexBasis: '31%',
    flexGrow: 1,
    backgroundColor: '#ffffff',
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  expandEmoji: {
    fontSize: 14,
    marginBottom: 2,
  },
  expandValue: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.text,
  },
  expandLabel: {
    fontSize: 10,
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.3,
    marginTop: 2,
  },
});
