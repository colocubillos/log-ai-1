import { useEffect } from 'react';
import { ActivityIndicator, View } from 'react-native';
import { GestureHandlerRootView } from 'react-native-gesture-handler';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { Slot, useRouter, useSegments } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { AuthProvider, useAuth } from '../context/AuthContext';
import { BleProvider } from '../context/BleContext';
import { COLORS } from '../constants/theme';

function RootNavigation() {
  const { isLoading, token, user } = useAuth();
  const router = useRouter();
  const segments = useSegments();

  useEffect(() => {
    if (isLoading) return;
    const current = segments[0];

    if (!token) {
      if (current !== 'login') router.replace('/login');
    } else if (!user?.onboarded) {
      if (current !== 'onboarding') router.replace('/onboarding');
    } else if (current === 'login' || current === 'onboarding') {
      router.replace('/(tabs)');
    }
  }, [isLoading, token, user?.onboarded, segments]);

  if (isLoading) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: COLORS.background }}>
        <ActivityIndicator color={COLORS.accent} size="large" />
      </View>
    );
  }

  return <Slot />;
}

export default function RootLayout() {
  return (
    <GestureHandlerRootView style={{ flex: 1 }}>
      <SafeAreaProvider>
        <AuthProvider>
          <BleProvider>
            <StatusBar style="dark" />
            <RootNavigation />
          </BleProvider>
        </AuthProvider>
      </SafeAreaProvider>
    </GestureHandlerRootView>
  );
}
