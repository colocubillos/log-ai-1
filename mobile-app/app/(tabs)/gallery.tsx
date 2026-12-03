import { useCallback } from 'react';
import { FlatList, Image, RefreshControl, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useFocusEffect, useRouter } from 'expo-router';
import { DeviceStatus } from '../../components/DeviceStatus';
import { SourceBadge } from '../../components/SourceBadge';
import { COLORS, RADIUS, SPACE } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api, ListMeal, RecentPhoto } from '../../lib/api';
import { usePolling } from '../../lib/usePolling';

const REFRESH_MS = 30000;
const PHOTOS_REFRESH_MS = 10000;

const kcal = (m: ListMeal) =>
  Math.round(m.meal_items.length ? m.meal_items.reduce((n, i) => n + (i.calories ?? 0), 0) : m.total_calories ?? 0);

// GET /meals, not /episodes: it also lists typed meals and carries calories, items and the review badge.
export default function Gallery() {
  const { token } = useAuth();
  const router = useRouter();

  const { data, error, isLoading, refresh } = usePolling<ListMeal[]>(
    useCallback(async () => (token ? api.getListMeals(token) : []), [token]),
    REFRESH_MS,
    [token],
  );
  // Every photo the necklace sent, food or not, so you can see what it sees.
  const photos = usePolling<RecentPhoto[]>(
    useCallback(async () => (token ? api.getRecentPhotos(token) : []), [token]),
    PHOTOS_REFRESH_MS,
    [token],
  );
  // Signed photo URLs expire: refetch every time the tab is shown.
  useFocusEffect(useCallback(() => { refresh(); photos.refresh(); }, [refresh, photos.refresh]));

  const photoGrid = (
    <View style={styles.photosBlock}>
      <Text style={styles.sectionTitle}>Latest photos</Text>
      {photos.data && photos.data.length ? (
        <View style={styles.grid}>
          {photos.data.map((p) => (
            <View key={p.id} style={styles.cell}>
              {p.url ? <Image source={{ uri: p.url }} style={styles.cellImg} /> : <View style={[styles.cellImg, styles.noThumb]} />}
              <Text style={styles.cellTime}>
                {p.created_at ? new Date(p.created_at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit', second: '2-digit' }) : ''}
                {p.meal_id ? ' · meal' : ''}
              </Text>
            </View>
          ))}
        </View>
      ) : (
        <Text style={styles.empty}>{photos.isLoading ? 'Loading…' : 'No photos yet.'}</Text>
      )}
      <Text style={styles.sectionTitle}>Meals</Text>
    </View>
  );

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={styles.header}>
        <Text style={styles.title}>Meals</Text>
        <DeviceStatus />
      </View>

      {error && !data ? (
        <Text style={styles.error}>Couldn't load meals: {error.message}</Text>
      ) : (
        <FlatList
          data={data ?? []}
          keyExtractor={(m) => m.id}
          contentContainerStyle={styles.list}
          refreshControl={<RefreshControl refreshing={false} onRefresh={refresh} tintColor={COLORS.accent} />}
          ListHeaderComponent={
            <>
              {photoGrid}
              {error ? <Text style={styles.error}>Refresh failed: {error.message}</Text> : null}
            </>
          }
          ListEmptyComponent={<Text style={styles.empty}>{isLoading ? 'Loading…' : 'No meals yet. A meal appears once the necklace sees you eating.'}</Text>}
          renderItem={({ item: m }) => (
            <TouchableOpacity style={styles.card} activeOpacity={0.85} onPress={() => router.push(`/meal/${m.id}`)}>
              {m.thumbnail_url ? (
                <Image source={{ uri: m.thumbnail_url }} style={styles.thumb} />
              ) : (
                <View style={[styles.thumb, styles.noThumb]}><Text style={styles.noThumbText}>Typed</Text></View>
              )}
              <View style={{ flex: 1 }}>
                <View style={styles.row}>
                  <Text style={styles.time}>
                    {new Date(m.started_at).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}
                  </Text>
                  {m.episode?.state === 'analyzed' ? <Text style={styles.review}>Auto-logged · Review</Text> : null}
                  {m.state === 'active' ? <Text style={styles.review}>● Eating now · updating</Text> : null}
                </View>
                {m.meal_items.map((i, k) => (
                  <View key={i.id ?? k} style={styles.itemRow}>
                    <Text style={styles.item} numberOfLines={1}>
                      {i.dish_name}{i.grams ? ` · ${Math.round(i.grams)} ${i.is_liquid ? 'ml' : 'g'}` : ''}
                    </Text>
                    <SourceBadge source={i.nutrition_source} />
                    <Text style={styles.itemKcal}>{Math.round(i.calories ?? 0)}</Text>
                  </View>
                ))}
                <Text style={styles.total}>{kcal(m)} kcal</Text>
              </View>
            </TouchableOpacity>
          )}
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.background },
  header: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingHorizontal: 20, paddingTop: 8, paddingBottom: 12 },
  title: { fontSize: 22, fontWeight: '700', color: COLORS.text },
  list: { paddingHorizontal: 20, paddingBottom: 40, gap: SPACE.sm },
  card: { flexDirection: 'row', gap: SPACE.md, backgroundColor: COLORS.card, borderRadius: RADIUS.md, padding: SPACE.sm, borderWidth: 1, borderColor: COLORS.border },
  thumb: { width: 84, height: 84, borderRadius: 10, backgroundColor: COLORS.track },
  noThumb: { alignItems: 'center', justifyContent: 'center' },
  noThumbText: { color: COLORS.textMuted, fontSize: 12 },
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 },
  time: { fontSize: 12, color: COLORS.textMuted },
  review: { fontSize: 11, fontWeight: '700', color: COLORS.accent },
  itemRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 2 },
  item: { flex: 1, fontSize: 14, color: COLORS.text },
  itemKcal: { fontSize: 13, color: COLORS.textMuted, minWidth: 32, textAlign: 'right' },
  total: { fontSize: 14, fontWeight: '700', color: COLORS.text, marginTop: 6 },
  empty: { color: COLORS.textMuted, fontSize: 14, marginTop: 40, textAlign: 'center' },
  photosBlock: { gap: SPACE.sm, marginBottom: SPACE.sm },
  sectionTitle: { fontSize: 15, fontWeight: '700', color: COLORS.text, marginTop: SPACE.sm },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  cell: { width: 140 },
  cellImg: { width: 140, height: 105, borderRadius: 8, backgroundColor: COLORS.track },
  cellTime: { fontSize: 11, color: COLORS.textMuted, marginTop: 2 },
  error: { color: COLORS.danger, fontSize: 14, margin: 20, textAlign: 'center' },
});
