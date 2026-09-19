"""Goal calculation — Mifflin-St Jeor BMR → TDEE → macro targets.
Ported from server.py:171-207."""

ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}


def calculate_goals(sex: str, weight_kg: float, height_cm: float, age: int, activity_level: str, goal: str) -> dict:
    if sex == "male":
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + 5
    else:
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age - 161

    tdee = bmr * ACTIVITY_MULTIPLIERS.get(activity_level, 1.2)

    if goal == "lose_weight":
        calorie_goal = tdee - 500
        protein_per_kg = 2.0
    elif goal == "gain_muscle":
        calorie_goal = tdee + 300
        protein_per_kg = 2.2
    elif goal == "body_recomp":
        calorie_goal = tdee - 250
        protein_per_kg = 2.2
    else:
        calorie_goal = tdee
        protein_per_kg = 1.6

    calorie_goal = max(calorie_goal, 1200)
    protein_g = weight_kg * protein_per_kg
    fat_g = (calorie_goal * 0.25) / 9
    carb_g = max((calorie_goal - protein_g * 4 - fat_g * 9) / 4, 0)

    return {
        "calorie_goal": round(calorie_goal),
        "protein_goal_g": round(protein_g),
        "carb_goal_g": round(carb_g),
        "fat_goal_g": round(fat_g),
    }
