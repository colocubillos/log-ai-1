import { useState } from 'react';
import { Dimensions, Image, Modal, ScrollView, StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { COLORS } from '../constants/theme';

// Full-screen pager over a session's frames (signed URLs, fetched fresh by the caller).
export function PhotoDetailModal({
  visible,
  frames,
  startIndex = 0,
  onClose,
}: {
  visible: boolean;
  frames: { url: string | null; taken_at: string }[];
  startIndex?: number;
  onClose: () => void;
}) {
  const width = Dimensions.get('window').width;
  const [page, setPage] = useState(startIndex);

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <View style={styles.root}>
        <ScrollView
          horizontal
          pagingEnabled
          showsHorizontalScrollIndicator={false}
          contentOffset={{ x: startIndex * width, y: 0 }}
          onMomentumScrollEnd={(e) => setPage(Math.round(e.nativeEvent.contentOffset.x / width))}
        >
          {frames.map((f, i) => (
            <View key={i} style={{ width, justifyContent: 'center' }}>
              {f.url ? (
                <Image source={{ uri: f.url }} style={{ width, height: width * 1.2 }} resizeMode="contain" />
              ) : (
                <Text style={styles.missing}>Photo unavailable</Text>
              )}
              <Text style={styles.time}>{new Date(f.taken_at).toLocaleTimeString()}</Text>
            </View>
          ))}
        </ScrollView>
        <Text style={styles.counter}>{frames.length ? `${page + 1} / ${frames.length}` : 'No photos'}</Text>
        <TouchableOpacity style={styles.close} onPress={onClose} accessibilityLabel="Close photos">
          <Ionicons name="close" size={22} color="#fff" />
        </TouchableOpacity>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#000', justifyContent: 'center' },
  close: {
    position: 'absolute', top: 50, right: 16, backgroundColor: 'rgba(255,255,255,0.2)',
    borderRadius: 18, width: 36, height: 36, alignItems: 'center', justifyContent: 'center',
  },
  counter: { position: 'absolute', bottom: 40, alignSelf: 'center', color: '#fff', fontSize: 14 },
  time: { color: COLORS.textMuted, textAlign: 'center', marginTop: 8, fontSize: 12 },
  missing: { color: '#fff', textAlign: 'center' },
});
