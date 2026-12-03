import { useCallback, useEffect, useMemo, useState } from 'react';
import { ActivityIndicator, Image, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { PhotoDetailModal } from '../../components/PhotoDetailModal';
import { PrimaryButton } from '../../components/PrimaryButton';
import { SourceBadge } from '../../components/SourceBadge';
import { COLORS, RADIUS, SPACE } from '../../constants/theme';
import { useAuth } from '../../context/AuthContext';
import { api, ConfirmBody, EpisodeDetail, ListMeal, Nutrition } from '../../lib/api';

// One editable line of the cart. Episode meals edit the model's cart (index) and are saved
// through /confirm; typed meals edit their own items and are saved through PUT /meals/{id}/items.
interface Row {
  key: string;
  index: number | null; // cart index of a model item; null = typed / added
  base: ListMeal['meal_items'][number] | null; // original typed item, passed through on save
  name: string;
  brand: string | null;
  liquid?: boolean; // drinks are measured in ml (1 ml = 1 g in the prompt)
  fullGrams: number; // grams of the whole portion
  eatenText: string; // grams eaten, as typed
  fraction: number;
  kcal: number;
  macros: Nutrition;
  source: string | null;
  removed: boolean;
}

const r1 = (n: number) => String(Math.round(n * 10) / 10);
const ZERO: Nutrition = { calories: 0, protein_g: 0, carbs_g: 0, fat_g: 0 };

function rowsFromMeal(meal: ListMeal, ep: EpisodeDetail | null): Row[] {
  if (!ep) {
    return meal.meal_items.map((it, k) => ({
      key: it.id ?? String(k), index: null, base: it, name: it.dish_name, brand: it.brand ?? null,
      fullGrams: it.grams ?? 0, eatenText: it.grams ? r1(it.grams) : '', fraction: 1, kcal: it.calories ?? 0,
      macros: ZERO, source: it.nutrition_source ?? null, removed: false,
    }));
  }
  const finals = ep.confirmation?.final_items ?? [];
  const rows: Row[] = ep.cart.map((c) => {
    const f = finals.find((x) => x.index === c.index);
    const src = f ?? c;
    const full = (f ? f.grams : c.portion_grams_start) ?? 0;
    const fraction = src.consumed_fraction;
    // The saved meal item is the truth for calories and source (confirmation numbers can be stale).
    const mi = meal.meal_items.find((m) => m.dish_name === src.dish_name);
    return {
      key: `c${c.index}`, index: c.index, base: null, name: src.dish_name, brand: src.brand,
      fullGrams: full, eatenText: full ? r1(full * fraction) : '', fraction,
      kcal: mi?.calories ?? src.nutrition_consumed.calories, macros: src.nutrition_consumed, source: mi?.nutrition_source ?? src.nutrition_source,
      removed: !!ep.confirmation && !f, liquid: !!mi?.is_liquid,
    };
  });
  finals.filter((f) => f.index === null).forEach((f, k) => {
    const full = f.grams ?? 0;
    const mi = meal.meal_items.find((m) => m.dish_name === f.dish_name);
    rows.push({
      key: `a${k}`, index: null, base: null, name: f.dish_name, brand: f.brand, fullGrams: full,
      eatenText: full ? r1(full * f.consumed_fraction) : '', fraction: f.consumed_fraction,
      kcal: mi?.calories ?? f.nutrition_consumed.calories, macros: f.nutrition_consumed, source: mi?.nutrition_source ?? f.nutrition_source, removed: false,
    });
  });
  return rows;
}

// Full-portion grams after the user's edit; untouched text keeps the exact stored value.
function fullGramsOf(r: Row, initialText: string | undefined): number {
  if (r.eatenText === initialText) return r.fullGrams;
  const eaten = Number(r.eatenText);
  if (!(eaten > 0)) return 0;
  return r.fraction > 0 ? eaten / r.fraction : eaten;
}

export default function MealScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { token } = useAuth();
  const router = useRouter();
  const [meal, setMeal] = useState<ListMeal | null>(null);
  const [ep, setEp] = useState<EpisodeDetail | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [initial, setInitial] = useState('');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDismiss, setConfirmDismiss] = useState(false);
  const [photosOpen, setPhotosOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [newGrams, setNewGrams] = useState('');

  const load = useCallback(async () => {
    if (!token) return;
    try {
      // No single-meal route: pick it out of the newest 100.
      const m = (await api.getListMeals(token)).find((x) => x.id === id);
      if (!m) throw new Error('Meal not found (it may have been dismissed).');
      const e = m.episode ? await api.getEpisode(token, m.episode.id) : null;
      const r = rowsFromMeal(m, e);
      setMeal(m); setEp(e); setRows(r); setInitial(JSON.stringify(r)); setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : 'Could not load this meal.');
    }
  }, [token, id]);
  useEffect(() => { load(); }, [load]);

  const dirty = JSON.stringify(rows) !== initial;
  const visible = rows.filter((r) => !r.removed);
  const total = useMemo(() => visible.reduce((n, r) => n + r.kcal, 0), [rows]);
  const initialText = useMemo(() => {
    const init: Row[] = initial ? JSON.parse(initial) : [];
    return Object.fromEntries(init.map((r) => [r.key, r.eatenText]));
  }, [initial]);
  const reviewable = !ep || ep.state === 'analyzed' || ep.state === 'confirmed';
  const pendingReview = ep?.state === 'analyzed';

  const patch = (key: string, p: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...p } : r)));

  const addRow = () => {
    const name = newName.trim();
    if (!name) return;
    setRows((rs) => [...rs, {
      key: `n${Date.now()}`, index: null, base: null, name, brand: null, fullGrams: 0,
      eatenText: newGrams.trim(), fraction: 1, kcal: 0, macros: ZERO, source: null, removed: false,
    }]);
    setNewName(''); setNewGrams('');
  };

  const run = async (fn: () => Promise<unknown>, after: () => void) => {
    setBusy(true); setSaveError(null);
    try { await fn(); after(); } catch (e) { setSaveError(e instanceof Error ? e.message : 'Something went wrong.'); }
    finally { setBusy(false); }
  };

  const save = () => {
    if (!token || !meal) return;
    if (!visible.length) { setSaveError('Add an item, or dismiss this meal.'); return; }
    const grams = (r: Row) => fullGramsOf(r, initialText[r.key]);
    if (ep) {
      const body: ConfirmBody = { items: [], added_items: [] };
      for (const r of rows) {
        if (r.index !== null) {
          body.items.push(r.removed ? { index: r.index, keep: false } : {
            index: r.index, keep: true, consumed_fraction: r.fraction, dish_name: r.name,
            brand: r.brand ?? '', ...(grams(r) > 0 ? { grams: grams(r) } : {}),
          });
        } else if (!r.removed) {
          body.added_items.push({
            dish_name: r.name, consumed_fraction: r.fraction, ...(grams(r) > 0 ? { grams: grams(r) } : {}),
            calories: Math.round(r.macros.calories), protein_g: Math.round(r.macros.protein_g),
            carbs_g: Math.round(r.macros.carbs_g), fat_g: Math.round(r.macros.fat_g),
            ...(r.brand ? { brand: r.brand } : {}),
          });
        }
      }
      run(() => api.confirmEpisode(token, ep.id, body), load);
    } else {
      const items = visible.map((r) => {
        const g = grams(r);
        const b = r.base;
        return {
          dish_name: r.name, brand: r.brand, grams: g > 0 ? g : null,
          ...(b ? {
            calories: Math.round(b.calories ?? 0), protein_g: Math.round(b.protein_g ?? 0), carbs_g: Math.round(b.carbs_g ?? 0),
            fat_g: Math.round(b.fat_g ?? 0), fiber_g: Math.round(b.fiber_g ?? 0), sugar_g: Math.round(b.sugar_g ?? 0),
            sodium_mg: Math.round(b.sodium_mg ?? 0), water_ml: Math.round(b.water_ml ?? 0),
            portion_size: b.portion_size ?? 'manual', is_liquid: !!b.is_liquid,
          } : {}),
        };
      });
      run(() => api.replaceMealItems(token, meal.id, items), load);
    }
  };

  const dismiss = () => {
    if (!token || !ep) return;
    if (!confirmDismiss) { setConfirmDismiss(true); return; }
    run(() => api.dismissEpisode(token, ep.id), () => router.back());
  };

  return (
    <SafeAreaView style={styles.safe} edges={['top', 'bottom']}>
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.back()} hitSlop={12} accessibilityLabel="Back">
          <Ionicons name="chevron-back" size={26} color={COLORS.text} />
        </TouchableOpacity>
        <Text style={styles.title}>Meal</Text>
      </View>

      {loadError ? (
        <View style={styles.center}>
          <Text style={styles.error}>{loadError}</Text>
          <PrimaryButton label="Retry" variant="outline" onPress={load} style={{ marginTop: SPACE.md }} />
        </View>
      ) : !meal ? (
        <View style={styles.center}><ActivityIndicator color={COLORS.accent} /></View>
      ) : (
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <View style={styles.top}>
            {ep && ep.frames.length ? (
              <TouchableOpacity onPress={() => setPhotosOpen(true)} accessibilityLabel="Open photos">
                {ep.frames[0].url ? <Image source={{ uri: ep.frames[0].url }} style={styles.thumb} /> : <View style={styles.thumb} />}
                <Text style={styles.photoCount}>{ep.frames.length} photos</Text>
              </TouchableOpacity>
            ) : null}
            <View style={{ flex: 1 }}>
              <Text style={styles.time}>{new Date(meal.started_at).toLocaleString()}</Text>
              <Text style={styles.state}>
                {meal.state === 'active' ? '● Eating now · estimate updates until you finish' : pendingReview ? 'Auto-logged · Review' : ep?.state === 'confirmed' ? 'Confirmed' : meal.source === 'manual' ? 'Typed meal' : ''}
              </Text>
              <Text style={styles.total}>{Math.round(total)} kcal</Text>
            </View>
          </View>

          {visible.map((r) => (
            <View key={r.key} style={styles.item}>
              <View style={styles.itemHead}>
                <TextInput style={styles.nameInput} value={r.name} editable={reviewable} onChangeText={(t) => patch(r.key, { name: t })} />
                <SourceBadge source={r.source} />
                <Text style={styles.kcal}>{Math.round(r.kcal)}</Text>
                {reviewable ? (
                  <TouchableOpacity onPress={() => (r.key.startsWith('n') ? setRows((rs) => rs.filter((x) => x.key !== r.key)) : patch(r.key, { removed: true }))}
                    hitSlop={10} accessibilityLabel={`Remove ${r.name}`}>
                    <Ionicons name="close-circle" size={22} color={COLORS.danger} />
                  </TouchableOpacity>
                ) : null}
              </View>
              <View style={styles.gramRow}>
                <TextInput
                  style={styles.gramInput} value={r.eatenText} editable={reviewable} placeholder="grams"
                  keyboardType="decimal-pad" onChangeText={(t) => patch(r.key, { eatenText: t.replace(/[^0-9.]/g, '') })}
                />
                <Text style={styles.gramUnit}>{r.liquid || r.base?.is_liquid ? 'ml' : 'g'} eaten{r.index !== null && r.fraction < 1 ? ` (${Math.round(r.fraction * 100)}% of portion)` : ''}</Text>
              </View>
            </View>
          ))}
          {!visible.length ? <Text style={styles.empty}>No items.</Text> : null}

          {reviewable ? (
            <View style={styles.addRow}>
              <TextInput style={[styles.nameInput, { flex: 1 }]} value={newName} placeholder="Add an item" onChangeText={setNewName} />
              <TextInput style={styles.gramInput} value={newGrams} placeholder="g" keyboardType="decimal-pad"
                onChangeText={(t) => setNewGrams(t.replace(/[^0-9.]/g, ''))} />
              <TouchableOpacity onPress={addRow} disabled={!newName.trim()} hitSlop={8} accessibilityLabel="Add item">
                <Ionicons name="add-circle" size={30} color={newName.trim() ? COLORS.accent : COLORS.border} />
              </TouchableOpacity>
            </View>
          ) : null}

          {saveError ? <Text style={styles.error}>{saveError}</Text> : null}

          {reviewable ? (
            <PrimaryButton
              label={pendingReview ? (dirty ? 'Confirm with changes' : 'Confirm') : 'Save changes'}
              disabled={!pendingReview && !dirty} loading={busy} onPress={save} style={{ marginTop: SPACE.md }}
            />
          ) : null}
          {ep && reviewable ? (
            <PrimaryButton
              label={confirmDismiss ? 'Tap again to dismiss' : 'Not a meal · Dismiss'} variant="outline"
              disabled={busy} onPress={dismiss} style={{ marginTop: SPACE.sm }}
            />
          ) : null}
        </ScrollView>
      )}

      {ep ? <PhotoDetailModal visible={photosOpen} frames={ep.frames} onClose={() => setPhotosOpen(false)} /> : null}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.background },
  header: { flexDirection: 'row', alignItems: 'center', gap: SPACE.sm, paddingHorizontal: 12, paddingVertical: SPACE.sm },
  title: { fontSize: 22, fontWeight: '700', color: COLORS.text },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: SPACE.lg },
  body: { padding: 20, paddingBottom: 60 },
  top: { flexDirection: 'row', gap: SPACE.md, marginBottom: SPACE.md, alignItems: 'center' },
  thumb: { width: 96, height: 96, borderRadius: RADIUS.md, backgroundColor: COLORS.track },
  photoCount: { fontSize: 11, color: COLORS.textMuted, textAlign: 'center', marginTop: 2 },
  time: { fontSize: 13, color: COLORS.textMuted },
  state: { fontSize: 12, fontWeight: '700', color: COLORS.accent, marginTop: 2 },
  total: { fontSize: 28, fontWeight: '800', color: COLORS.text, marginTop: 4 },
  item: { backgroundColor: COLORS.card, borderRadius: RADIUS.md, borderWidth: 1, borderColor: COLORS.border, padding: SPACE.sm + 4, marginBottom: SPACE.sm },
  itemHead: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  nameInput: { flex: 1, fontSize: 15, fontWeight: '600', color: COLORS.text, paddingVertical: 6, paddingHorizontal: 8, borderRadius: 8, backgroundColor: COLORS.background, borderWidth: 1, borderColor: COLORS.border },
  kcal: { fontSize: 14, fontWeight: '700', color: COLORS.text, minWidth: 34, textAlign: 'right' },
  gramRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 8 },
  gramInput: { width: 72, fontSize: 15, color: COLORS.text, paddingVertical: 6, paddingHorizontal: 8, borderRadius: 8, backgroundColor: COLORS.background, borderWidth: 1, borderColor: COLORS.border },
  gramUnit: { fontSize: 13, color: COLORS.textMuted },
  addRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: SPACE.sm },
  empty: { color: COLORS.textMuted, textAlign: 'center', marginVertical: SPACE.md },
  error: { color: COLORS.danger, fontSize: 14, marginTop: SPACE.md, textAlign: 'center' },
});
