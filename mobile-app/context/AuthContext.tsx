import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { api, ApiUser, ProfilePayload } from '../lib/api';
import { STORAGE_KEYS } from '../lib/storage';

interface AuthContextValue {
  isLoading: boolean;
  token: string | null;
  user: ApiUser | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  updateProfile: (payload: Partial<ProfilePayload>) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [isLoading, setIsLoading] = useState(true);
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<ApiUser | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const [storedToken, storedUser] = await Promise.all([
          AsyncStorage.getItem(STORAGE_KEYS.token),
          AsyncStorage.getItem(STORAGE_KEYS.user),
        ]);
        if (storedToken) setToken(storedToken);
        if (storedUser) setUser(JSON.parse(storedUser));
      } finally {
        setIsLoading(false);
      }
    })();
  }, []);

  const login = async (username: string, password: string) => {
    const { token: newToken, user: newUser } = await api.login(username, password);
    setToken(newToken);
    setUser(newUser);
    await AsyncStorage.multiSet([
      [STORAGE_KEYS.token, newToken],
      [STORAGE_KEYS.user, JSON.stringify(newUser)],
    ]);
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

  const updateProfile = async (payload: Partial<ProfilePayload>) => {
    if (!token) throw new Error('Not authenticated');
    const { user: updated } = await api.updateProfile(token, payload);
    setUser(updated);
    await AsyncStorage.setItem(STORAGE_KEYS.user, JSON.stringify(updated));
  };

  const value = useMemo(
    () => ({ isLoading, token, user, login, logout, updateProfile }),
    [isLoading, token, user]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
