import { useCallback, useState } from 'react';
import { Dimensions, FlatList, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { ConnectionBadge } from '../../components/ConnectionBadge';
import { PhotoGridItem } from '../../components/PhotoGridItem';
import { PhotoDetailModal } from '../../components/PhotoDetailModal';
import { COLORS } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api, Meal } from '../../lib/api';
import { usePolling } from '../../lib/usePolling';

const REFRESH_MS = 10000;
const COLUMNS = 2;
const GAP = 8;

interface GalleryData {
  filenames: string[];
  mealsByFilename: Record<string, Meal>;
}

export default function Gallery() {
  const { token } = useAuth();
  const [selected, setSelected] = useState<{ uri: string; meal: Meal } | null>(null);

  const fetchGallery = useCallback(async (): Promise<GalleryData> => {
    if (!token) return { filenames: [], mealsByFilename: {} };
    const [filenames, today] = await Promise.all([api.getPhotos(token), api.getToday(token)]);
    const mealsByFilename: Record<string, Meal> = {};
    for (const meal of today.meals) {
      if (meal.photo_filename) mealsByFilename[meal.photo_filename] = meal;
    }
    return { filenames, mealsByFilename };
  }, [token]);

  const { data, refresh } = usePolling<GalleryData>(fetchGallery, REFRESH_MS, [token]);

  const filenames = (data?.filenames ?? []).filter((f) => data?.mealsByFilename[f]);
  const screenWidth = Dimensions.get('window').width;
  const itemSize = (screenWidth - 20 * 2 - GAP * (COLUMNS - 1)) / COLUMNS;
  const authHeader = token ? `Bearer ${token}` : undefined;

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={styles.header}>
        <Text style={styles.title}>Gallery</Text>
        <ConnectionBadge />
      </View>

      <FlatList
        data={filenames}
        keyExtractor={(f) => f}
        numColumns={COLUMNS}
        contentContainerStyle={styles.gridContent}
        columnWrapperStyle={{ gap: GAP }}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refresh} tintColor={COLORS.accent} />}
        ListEmptyComponent={
          <Text style={styles.emptyText}>No photos yet today.</Text>
        }
        renderItem={({ item }) => {
          const meal = data!.mealsByFilename[item];
          const uri = api.photoUrl(item);
          return (
            <PhotoGridItem
              uri={uri}
              meal={meal}
              itemSize={itemSize}
              authHeader={authHeader}
              onPress={() => setSelected({ uri, meal })}
            />
          );
        }}
      />

      <PhotoDetailModal
        visible={!!selected}
        uri={selected?.uri ?? null}
        meal={selected?.meal ?? null}
        authHeader={authHeader}
        onClose={() => setSelected(null)}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: 20,
    paddingTop: 8,
    paddingBottom: 12,
  },
  title: {
    fontSize: 22,
    fontWeight: '700',
    color: COLORS.text,
  },
  gridContent: {
    paddingHorizontal: 20,
    paddingBottom: 40,
  },
  emptyText: {
    color: COLORS.textMuted,
    fontSize: 14,
    marginTop: 40,
    textAlign: 'center',
  },
});
