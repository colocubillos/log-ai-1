export const COLORS = {
  background: '#ffffff',
  text: '#000000',
  textMuted: '#6b6b6b',
  accent: '#00c46a',
  accentSoft: '#e6f9ee',
  track: '#eeeeee',
  border: '#e5e5e5',
  danger: '#e0353f',
  card: '#fafafa',
};

export const RING_COLORS = {
  calories: '#111111',
  protein: '#ff6b6b',
  carbs: '#fbbf24',
  fats: '#6bcb77',
};

export const MACRO_SOFT = {
  protein: '#fee2e2',
  carbs: '#fef9c3',
  fats: '#dcfce7',
};

export const SPACE = { xs: 4, sm: 8, md: 16, lg: 24, xl: 40 };
export const RADIUS = { md: 14, lg: 20, pill: 999 };

export const TYPE = {
  h1: { fontSize: 30, fontWeight: '800', letterSpacing: -0.5 },
  h2: { fontSize: 22, fontWeight: '700', letterSpacing: -0.3 },
  body: { fontSize: 16, fontWeight: '400' },
  label: { fontSize: 13, fontWeight: '600' },
  caption: { fontSize: 13, fontWeight: '400' },
} as const;
