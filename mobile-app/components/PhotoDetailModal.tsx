import { Image, Modal, ScrollView, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { Meal } from '../lib/api';
import { COLORS } from '../constants/theme';

export function PhotoDetailModal({
  visible,
  uri,
  meal,
  authHeader,
  onClose,
}: {
  visible: boolean;
  uri: string | null;
  meal: Meal | null;
  authHeader?: string;
  onClose: () => void;
}) {
  if (!meal || !uri) return null;
  const d = meal.data;

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <ScrollView style={styles.safe} contentContainerStyle={{ paddingBottom: 40 }}>
        <Image source={{ uri, headers: authHeader ? { Authorization: authHeader } : undefined }} style={styles.image} />
        <TouchableOpacity style={styles.closeButton} onPress={onClose}>
          <Ionicons name="close" size={22} color="#fff" />
        </TouchableOpacity>

        <View style={styles.content}>
          <Text style={styles.dishName}>{d.dish_name}</Text>
          {d.brand ? <Text style={styles.brand}>{d.brand}</Text> : null}
          <Text style={styles.time}>{new Date(meal.timestamp).toLocaleString()}</Text>

          <View style={styles.grid}>
            <Stat label="Calories" value={`${Math.round(d.calories)}`} />
            <Stat label="Protein" value={`${Math.round(d.protein_g)} g`} />
            <Stat label="Carbs" value={`${Math.round(d.carbs_g)} g`} />
            <Stat label="Fats" value={`${Math.round(d.fats_g)} g`} />
            <Stat label="Fiber" value={`${Math.round(d.fiber_g)} g`} />
            <Stat label="Sugar" value={`${Math.round(d.sugar_g)} g`} />
            <Stat label="Sodium" value={`${Math.round(d.sodium_mg)} mg`} />
            {d.is_liquid && <Stat label="Water" value={`${Math.round(d.water_ml)} ml`} />}
            <Stat label="Portion eaten" value={`${d.portion_eaten_percent}%`} />
            <Stat label="Confidence" value={`${d.confidence_percent}%`} />
          </View>

          <Text style={styles.portionDescription}>{d.portion_size}</Text>
        </View>
      </ScrollView>
    </Modal>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.stat}>
      <Text style={styles.statValue}>{value}</Text>
      <Text style={styles.statLabel}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  image: {
    width: '100%',
    height: 380,
    backgroundColor: COLORS.track,
  },
  closeButton: {
    position: 'absolute',
    top: 50,
    right: 16,
    backgroundColor: 'rgba(0,0,0,0.5)',
    borderRadius: 18,
    width: 36,
    height: 36,
    alignItems: 'center',
    justifyContent: 'center',
  },
  content: {
    padding: 20,
  },
  dishName: {
    fontSize: 24,
    fontWeight: '800',
    color: COLORS.text,
  },
  brand: {
    fontSize: 15,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  time: {
    fontSize: 13,
    color: COLORS.textMuted,
    marginTop: 6,
    marginBottom: 20,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 12,
  },
  stat: {
    width: '30%',
    backgroundColor: COLORS.card,
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: 'center',
  },
  statValue: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.text,
  },
  statLabel: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 4,
  },
  portionDescription: {
    fontSize: 14,
    color: COLORS.textMuted,
    marginTop: 20,
    fontStyle: 'italic',
  },
});
