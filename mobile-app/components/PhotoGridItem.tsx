import { Image, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { Meal } from '../lib/api';
import { COLORS } from '../constants/theme';

const GAP = 8;

export function PhotoGridItem({
  uri,
  meal,
  itemSize,
  onPress,
  authHeader,
}: {
  uri: string;
  meal: Meal;
  itemSize: number;
  onPress: () => void;
  authHeader?: string;
}) {
  return (
    <TouchableOpacity
      style={[styles.wrap, { width: itemSize, height: itemSize, marginBottom: GAP }]}
      onPress={onPress}
      activeOpacity={0.85}
    >
      <Image source={{ uri, headers: authHeader ? { Authorization: authHeader } : undefined }} style={styles.image} />
      <View style={styles.overlay}>
        <Text style={styles.dish} numberOfLines={1}>
          {meal.data.dish_name}
        </Text>
        <Text style={styles.calories}>{Math.round(meal.data.calories)} cal</Text>
      </View>
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  wrap: {
    borderRadius: 12,
    overflow: 'hidden',
    backgroundColor: COLORS.track,
  },
  image: {
    width: '100%',
    height: '100%',
  },
  overlay: {
    position: 'absolute',
    bottom: 0,
    left: 0,
    right: 0,
    paddingHorizontal: 8,
    paddingVertical: 6,
    backgroundColor: 'rgba(0,0,0,0.55)',
  },
  dish: {
    color: '#fff',
    fontSize: 12,
    fontWeight: '700',
  },
  calories: {
    color: '#fff',
    fontSize: 11,
    marginTop: 1,
  },
});
