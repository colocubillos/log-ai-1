import { StyleSheet, Text, View } from 'react-native';
import { COLORS } from '../constants/theme';

// Same mapping as web-app CartEditor.sourceLabel.
export function sourceLabel(source?: string | null): string | null {
  if (!source) return null;
  if (source.startsWith('usda')) return 'USDA';
  if (source === 'off' || source === 'brand_crawl' || source === 'packaged_brand') return 'Brand';
  if (source === 'vlm_estimate' || source === 'visual_estimate') return 'AI estimate';
  if (source === 'manual') return 'Manual';
  return source;
}

export function SourceBadge({ source }: { source?: string | null }) {
  const label = sourceLabel(source);
  if (!label) return null;
  return (
    <View style={styles.badge}>
      <Text style={styles.text}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  badge: { backgroundColor: COLORS.track, borderRadius: 6, paddingHorizontal: 6, paddingVertical: 1 },
  text: { fontSize: 10, fontWeight: '600', color: COLORS.textMuted },
});
