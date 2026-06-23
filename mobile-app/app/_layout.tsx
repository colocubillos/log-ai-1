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
  const { isLoading, token, hasOnboarded, hasRegisteredBefore } = useAuth();
  const router = useRouter();
  const segments = useSegments();

  useEffect(() => {
    if (isLoading) return;
    const current = segments[0];
    const unauthScreens = ['onboarding', 'login', 'signup'];

    if (!hasOnboarded) {
      if (current !== 'onboarding') router.replace('/onboarding');
    } else if (!token) {
      // Once onboarded, the user can freely move between login and signup
      // (e.g. via "create an account" / "log in instead" links) — only force
      // a default landing screen if they're not on either already.
      if (current !== 'login' && current !== 'signup') {
        router.replace(hasRegisteredBefore ? '/login' : '/signup');
      }
    } else if (unauthScreens.includes(current as string)) {
      router.replace('/(tabs)');
    }
  }, [isLoading, hasOnboarded, hasRegisteredBefore, token, segments]);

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
