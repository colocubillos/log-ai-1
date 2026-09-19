from pydantic import BaseModel, Field
from typing import Optional
from app.models.enums import ActivityLevel, Goal, MealSource, Sex


class ProfileUpdate(BaseModel):
    display_name: Optional[str] = None
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None
    age: Optional[int] = None
    sex: Optional[Sex] = None
    activity_level: Optional[ActivityLevel] = None
    goal: Optional[Goal] = None


class ProfileResponse(BaseModel):
    id: str
    display_name: Optional[str] = None
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None
    age: Optional[int] = None
    sex: Optional[str] = None
    activity_level: Optional[str] = None
    goal: Optional[str] = None
    calorie_goal: Optional[int] = None
    protein_goal_g: Optional[int] = None
    carb_goal_g: Optional[int] = None
    fat_goal_g: Optional[int] = None
    onboarded: bool = False


class ManualMealRequest(BaseModel):
    dish_name: str
    brand: Optional[str] = None
    calories: int = 0
    protein_g: int = 0
    carbs_g: int = 0
    fat_g: int = 0
    fiber_g: int = 0
    sugar_g: int = 0
    sodium_mg: int = 0
    water_ml: int = 0
    portion_size: str = "manual"
    is_liquid: bool = False
    source: MealSource = MealSource.MANUAL


class MealItemResponse(BaseModel):
    id: str
    dish_name: str
    brand: Optional[str] = None
    calories: float = 0
    protein_g: float = 0
    carbs_g: float = 0
    fat_g: float = 0
    fiber_g: float = 0
    sugar_g: float = 0
    sodium_mg: float = 0
    portion_eaten_percent: int = 100
    confidence: Optional[float] = None


class MealResponse(BaseModel):
    id: str
    state: str
    source: str
    started_at: str
    items: list[MealItemResponse] = []
    total_calories: float = 0
    total_protein_g: float = 0
    total_carbs_g: float = 0
    total_fat_g: float = 0


class TodayResponse(BaseModel):
    date: str
    total_calories: float = 0
    total_protein_g: float = 0
    total_carbs_g: float = 0
    total_fat_g: float = 0
    meals: list[MealResponse] = []
    goals: Optional[dict] = None


class NutritionScoreResponse(BaseModel):
    date: str
    score: int
    total_calories: float
    total_protein_g: float
    total_carbs_g: float
    total_fat_g: float
    meal_count: int
