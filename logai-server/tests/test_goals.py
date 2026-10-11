from app.services.goals import calculate_goals


def test_calculate_goals_male_maintain():
    # BMR = 10*80 + 6.25*180 - 5*30 + 5 = 1780
    # TDEE = 1780 * 1.55 (moderate) = 2759.0
    # maintain: calorie_goal = tdee, protein_per_kg = 1.6
    # protein_g = 80 * 1.6 = 128.0
    # fat_g = (2759.0 * 0.25) / 9 = 76.638888...
    # carb_g = (2759.0 - 128.0*4 - 76.638888...*9) / 4 = 389.3125
    result = calculate_goals("male", 80, 180, 30, "moderate", "maintain")
    assert result == {
        "calorie_goal": 2759,
        "protein_goal_g": 128,
        "carb_goal_g": 389,
        "fat_goal_g": 77,
    }


def test_calculate_goals_female_lose_weight():
    # BMR = 10*65 + 6.25*165 - 5*28 - 161 = 650 + 1031.25 - 140 - 161 = 1380.25
    # TDEE = 1380.25 * 1.375 (light) = 1897.84375
    # lose_weight: calorie_goal = tdee - 500 = 1397.84375, protein_per_kg = 2.0
    # protein_g = 65 * 2.0 = 130.0
    # fat_g = (1397.84375 * 0.25) / 9 = 38.8289...
    # carb_g = (1397.84375 - 130.0*4 - fat_g*9) / 4 = 132.0957...
    result = calculate_goals("female", 65, 165, 28, "light", "lose_weight")
    assert result == {
        "calorie_goal": 1398,
        "protein_goal_g": 130,
        "carb_goal_g": 132,
        "fat_goal_g": 39,
    }


def test_calculate_goals_applies_1200_kcal_floor():
    # BMR = 10*40 + 6.25*150 - 5*25 + 5 = 400 + 937.5 - 125 + 5 = 1217.5
    # TDEE = 1217.5 * 1.2 (sedentary) = 1461.0
    # lose_weight: tdee - 500 = 961.0 -> floored to 1200
    result = calculate_goals("male", 40, 150, 25, "sedentary", "lose_weight")
    assert result["calorie_goal"] == 1200
