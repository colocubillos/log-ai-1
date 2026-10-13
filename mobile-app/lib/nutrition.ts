export type Sex = 'male' | 'female';
export type ActivityLevel = 'sedentary' | 'light' | 'moderate' | 'active' | 'very_active';
export type Goal = 'lose_weight' | 'gain_muscle' | 'body_recomp' | 'maintain' | 'improve_health';

const ACTIVITY_MULTIPLIERS: Record<ActivityLevel, number> = {
  sedentary: 1.2,
  light: 1.375,
  moderate: 1.55,
  active: 1.725,
  very_active: 1.9,
};

export interface Goals {
  bmr: number;
  tdee: number;
  calorieGoal: number;
  proteinGoalG: number;
  carbsGoalG: number;
  fatsGoalG: number;
}

/**
 * Mifflin-St Jeor BMR -> TDEE -> goal-adjusted calorie & macro targets.
 * Mirrors calculate_goals() in logai-server/server.py so onboarding preview
 * matches what the backend stores at registration.
 */
export function calculateGoals(
  sex: Sex,
  weightKg: number,
  heightCm: number,
  age: number,
  activityLevel: ActivityLevel,
  goal: Goal
): Goals {
  const bmr =
    sex === 'male'
      ? 10 * weightKg + 6.25 * heightCm - 5 * age + 5
      : 10 * weightKg + 6.25 * heightCm - 5 * age - 161;

  const tdee = bmr * ACTIVITY_MULTIPLIERS[activityLevel];

  let calorieGoal: number;
  let proteinPerKg: number;
  if (goal === 'lose_weight') {
    calorieGoal = tdee - 500;
    proteinPerKg = 2.0;
  } else if (goal === 'gain_muscle') {
    calorieGoal = tdee + 300;
    proteinPerKg = 2.2;
  } else if (goal === 'body_recomp') {
    // Build muscle + lose fat at once needs a modest deficit (not a surplus) with
    // protein at the high end — there's no realistic way to do both with a surplus.
    calorieGoal = tdee - 250;
    proteinPerKg = 2.2;
  } else {
    calorieGoal = tdee;
    proteinPerKg = 1.6;
  }
  calorieGoal = Math.max(calorieGoal, 1200);

  const proteinG = weightKg * proteinPerKg;
  const fatsG = (calorieGoal * 0.25) / 9;
  const carbsG = Math.max((calorieGoal - proteinG * 4 - fatsG * 9) / 4, 0);

  return {
    bmr: Math.round(bmr),
    tdee: Math.round(tdee),
    calorieGoal: Math.round(calorieGoal),
    proteinGoalG: Math.round(proteinG),
    carbsGoalG: Math.round(carbsG),
    fatsGoalG: Math.round(fatsG),
  };
}

/** Round to one decimal so converted values don't print as 81.64663. */
export function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

export function kgToLbs(kg: number): number {
  return kg * 2.20462;
}

export function lbsToKg(lbs: number): number {
  return lbs / 2.20462;
}

export function cmToFtIn(cm: number): { ft: number; inch: number } {
  const totalInches = Math.round(cm / 2.54);
  return { ft: Math.floor(totalInches / 12), inch: totalInches % 12 };
}

export function ftInToCm(ft: number, inch: number): number {
  return (ft * 12 + inch) * 2.54;
}
