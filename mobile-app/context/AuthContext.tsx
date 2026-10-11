import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import { api, ApiUser, ProfilePayload, StagingProfile } from '../lib/api';
import { supabase } from '../lib/supabase';

interface AuthContextValue {
  isLoading: boolean;
  token: string | null;
  user: ApiUser | null;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string) => Promise<boolean>;
  logout: () => Promise<void>;
  updateProfile: (payload: Partial<ProfilePayload>) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

// Screens still read the old Flask user shape; map the staging profile onto it.
function toUser(p: StagingProfile, email: string): ApiUser {
  return {
    username: email,
    name: p.display_name ?? '',
    age: p.age ?? 0,
    weight_kg: p.weight_kg ?? 0,
    height_cm: p.height_cm ?? 0,
    sex: p.sex ?? 'male',
    activity_level: p.activity_level ?? '',
    goal: p.goal ?? '',
    bmr: 0,
    tdee: 0,
    calorie_goal: p.calorie_goal ?? 0,
    protein_goal_g: p.protein_goal_g ?? 0,
    carbs_goal_g: p.carb_goal_g ?? 0,
    fats_goal_g: p.fat_goal_g ?? 0,
    onboarded: p.onboarded,
    created_at: '',
  };
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [isLoading, setIsLoading] = useState(true);
  const [initialized, setInitialized] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState('');
  const [user, setUser] = useState<ApiUser | null>(null);

  // The Supabase session is the source of truth; refreshed tokens land here.
  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => {
      setToken(data.session?.access_token ?? null);
      setEmail(data.session?.user.email ?? '');
      setInitialized(true);
    });
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      setToken(session?.access_token ?? null);
      setEmail(session?.user.email ?? '');
    });
    return () => data.subscription.unsubscribe();
  }, []);

  // Load the profile on sign-in / startup only, not on every token refresh.
  const signedIn = !!token;
  useEffect(() => {
    if (!initialized) return;
    if (!signedIn) {
      setUser(null);
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    // ponytail: reads the latest token from state at effect time; fine since it only runs on sign-in
    api
      .getProfile(token!)
      .then((p) => setUser(toUser(p, email)))
      .catch(() => setUser(null))
      .finally(() => setIsLoading(false));
  }, [initialized, signedIn]);

  const login = async (emailInput: string, password: string) => {
    const { error } = await supabase.auth.signInWithPassword({ email: emailInput, password });
    if (error) throw error;
  };

  // Resolves false when Supabase wants the email confirmed before a session exists.
  const signup = async (emailInput: string, password: string) => {
    const { data, error } = await supabase.auth.signUp({ email: emailInput, password });
    if (error) throw error;
    return !!data.session;
  };

  const logout = async () => {
    await supabase.auth.signOut();
  };

  const updateProfile = async (payload: Partial<ProfilePayload>) => {
    if (!token) throw new Error('Not authenticated');
    const updated = await api.updateProfile(token, payload);
    setUser(toUser(updated, email));
  };

  const value = useMemo(
    () => ({ isLoading, token, user, login, signup, logout, updateProfile }),
    [isLoading, token, user, email]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
