import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { api, ApiUser, RegisterPayload } from '../lib/api';
import { STORAGE_KEYS } from '../lib/storage';
import { ActivityLevel, Goal, Sex } from '../lib/nutrition';

export interface OnboardingProfile {
  name: string;
  age: number;
  weightKg: number;
  heightCm: number;
  sex: Sex;
  activityLevel: ActivityLevel;
  goal: Goal;
}

interface AuthContextValue {
  isLoading: boolean;
  token: string | null;
  user: ApiUser | null;
  hasOnboarded: boolean;
  hasRegisteredBefore: boolean;
  onboardingProfile: OnboardingProfile | null;
  completeOnboarding: (profile: OnboardingProfile) => Promise<void>;
  signup: (email: string, password: string) => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  updateProfile: (payload: Partial<RegisterPayload>) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [isLoading, setIsLoading] = useState(true);
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<ApiUser | null>(null);
  const [hasOnboarded, setHasOnboarded] = useState(false);
  const [hasRegisteredBefore, setHasRegisteredBefore] = useState(false);
  const [onboardingProfile, setOnboardingProfile] = useState<OnboardingProfile | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const [storedToken, storedUser, storedOnboarded, storedRegistered, storedProfile] = await Promise.all([
          AsyncStorage.getItem(STORAGE_KEYS.token),
          AsyncStorage.getItem(STORAGE_KEYS.user),
          AsyncStorage.getItem(STORAGE_KEYS.hasOnboarded),
          AsyncStorage.getItem('logai.hasRegistered'),
          AsyncStorage.getItem(STORAGE_KEYS.onboardingProfile),
        ]);
        if (storedToken) setToken(storedToken);
        if (storedUser) setUser(JSON.parse(storedUser));
        setHasOnboarded(storedOnboarded === '1');
        setHasRegisteredBefore(storedRegistered === '1');
        if (storedProfile) setOnboardingProfile(JSON.parse(storedProfile));
      } finally {
        setIsLoading(false);
      }
    })();
  }, []);

  const completeOnboarding = async (profile: OnboardingProfile) => {
    setOnboardingProfile(profile);
    setHasOnboarded(true);
    await AsyncStorage.multiSet([
      [STORAGE_KEYS.onboardingProfile, JSON.stringify(profile)],
      [STORAGE_KEYS.hasOnboarded, '1'],
    ]);
  };

  const persistSession = async (newToken: string, newUser: ApiUser) => {
    setToken(newToken);
    setUser(newUser);
    await AsyncStorage.multiSet([
      [STORAGE_KEYS.token, newToken],
      [STORAGE_KEYS.user, JSON.stringify(newUser)],
    ]);
  };

  const signup = async (email: string, password: string) => {
    if (!onboardingProfile) throw new Error('Missing onboarding profile');
    const { token: newToken, user: newUser } = await api.register({
      email,
      password,
      name: onboardingProfile.name,
      age: onboardingProfile.age,
      weight_kg: onboardingProfile.weightKg,
      height_cm: onboardingProfile.heightCm,
      sex: onboardingProfile.sex,
      activity_level: onboardingProfile.activityLevel,
      goal: onboardingProfile.goal,
    });
    setHasRegisteredBefore(true);
    await AsyncStorage.setItem('logai.hasRegistered', '1');
    await persistSession(newToken, newUser);
  };

  const login = async (email: string, password: string) => {
    const { token: newToken, user: newUser } = await api.login(email, password);
    setHasRegisteredBefore(true);
    await AsyncStorage.setItem('logai.hasRegistered', '1');
    await persistSession(newToken, newUser);
  };

  const logout = async () => {
    if (token) {
      try {
        await api.logout(token);
      } catch {
        // best effort — still clear local session
      }
    }
    setToken(null);
    setUser(null);
    await AsyncStorage.multiRemove([STORAGE_KEYS.token, STORAGE_KEYS.user]);
  };

  const updateProfile = async (payload: Partial<RegisterPayload>) => {
    if (!token) throw new Error('Not authenticated');
    const { user: updated } = await api.updateProfile(token, payload);
    setUser(updated);
    await AsyncStorage.setItem(STORAGE_KEYS.user, JSON.stringify(updated));
  };

  const value = useMemo(
    () => ({
      isLoading,
      token,
      user,
      hasOnboarded,
      hasRegisteredBefore,
      onboardingProfile,
      completeOnboarding,
      signup,
      login,
      logout,
      updateProfile,
    }),
    [isLoading, token, user, hasOnboarded, hasRegisteredBefore, onboardingProfile]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
