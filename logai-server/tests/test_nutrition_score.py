from app.services.nutrition import calculate_score


def test_no_goals_returns_zero():
    assert calculate_score({"total_calories": 2000}, {}) == 0
    assert calculate_score({"total_calories": 2000}, None) == 0


def test_on_target_totals_applies_only_balance_penalties():
    # calorie_ratio = 2000/2000 = 1.0 -> no calorie penalty
    # protein_ratio = 150/150 = 1.0 -> no protein penalty
    # fiber = 10 < 15 -> -10; sugar = 60 > 50 -> -10; sodium = 2500 > 2300 -> -10
    totals = {
        "total_calories": 2000,
        "total_protein_g": 150,
        "total_fiber_g": 10,
        "total_sugar_g": 60,
        "total_sodium_mg": 2500,
    }
    goals = {"calorie_goal": 2000, "protein_goal_g": 150}
    assert calculate_score(totals, goals) == 70


def test_calories_at_1_3x_goal_triggers_40_point_penalty():
    # calorie_ratio = 2600/2000 = 1.3 > 1.2 -> -40
    # protein_goal_g = 0 -> protein branch skipped
    # fiber = 15 (not < 15), sugar/sodium default 0 -> no balance penalties
    totals = {"total_calories": 2600, "total_protein_g": 0, "total_fiber_g": 15}
    goals = {"calorie_goal": 2000, "protein_goal_g": 0}
    assert calculate_score(totals, goals) == 60


def test_protein_under_0_6x_goal_triggers_30_point_penalty():
    # calorie_ratio = 2000/2000 = 1.0 -> no calorie penalty
    # protein_ratio = 80/150 = 0.5333... < 0.6 -> -30
    # fiber = 15 (not < 15), sugar/sodium default 0 -> no balance penalties
    totals = {"total_calories": 2000, "total_protein_g": 80, "total_fiber_g": 15}
    goals = {"calorie_goal": 2000, "protein_goal_g": 150}
    assert calculate_score(totals, goals) == 70
