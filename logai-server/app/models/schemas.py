from pydantic import BaseModel, Field
from typing import Optional
from app.models.enums import ActivityLevel, DismissReason, Goal, MealSource, Sex


class ProfileUpdate(BaseModel):
    display_name: Optional[str] = None
    # Same ranges as the app's onboarding; a 0 from an emptied field is refused, not stored.
    height_cm: Optional[float] = Field(None, ge=100, le=250)
    weight_kg: Optional[float] = Field(None, ge=30, le=300)
    age: Optional[int] = Field(None, ge=13, le=120)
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
    grams: Optional[float] = Field(default=None, ge=0, le=5000)


class MealItemInput(BaseModel):
    """One item of a manual meal's edited item list (PUT /meals/{id}/items)."""
    dish_name: str = Field(min_length=1, max_length=120)
    brand: Optional[str] = Field(default=None, max_length=120)
    calories: int = Field(default=0, ge=0)
    protein_g: int = Field(default=0, ge=0)
    carbs_g: int = Field(default=0, ge=0)
    fat_g: int = Field(default=0, ge=0)
    fiber_g: int = Field(default=0, ge=0)
    sugar_g: int = Field(default=0, ge=0)
    sodium_mg: int = Field(default=0, ge=0)
    water_ml: int = Field(default=0, ge=0)
    portion_size: str = Field(default="manual", max_length=120)
    portion_eaten_percent: int = Field(default=100, ge=0, le=100)
    is_liquid: bool = False
    # Grams eaten. With grams (or no calories) the item is looked up in
    # food_reference and the reference numbers replace the typed ones.
    grams: Optional[float] = Field(default=None, ge=0, le=5000)


class MealItemsReplaceRequest(BaseModel):
    items: list[MealItemInput] = Field(min_length=1, max_length=32)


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


# --- Eating episodes ------------------------------------------------------------

class ConfirmItem(BaseModel):
    """One model-detected cart item the wearer keeps or removes; optional
    overrides of what the model estimated."""
    index: int = Field(ge=0, le=31)
    keep: bool
    consumed_fraction: Optional[float] = Field(default=None, ge=0, le=1)
    dish_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    # Grams of the full starting portion, and brand ("" clears it). A new
    # name, brand or grams re-grounds the item in food_reference.
    grams: Optional[float] = Field(default=None, ge=0, le=5000)
    brand: Optional[str] = Field(default=None, max_length=120)


class AddedItem(BaseModel):
    """An item the model missed. Macros are what was actually consumed."""
    dish_name: str = Field(min_length=1, max_length=120)
    consumed_fraction: float = Field(default=1.0, ge=0, le=1)
    calories: int = Field(default=0, ge=0)
    protein_g: int = Field(default=0, ge=0)
    carbs_g: int = Field(default=0, ge=0)
    fat_g: int = Field(default=0, ge=0)
    # Grams of the full portion; with grams (or no calories) the item is
    # looked up in food_reference.
    grams: Optional[float] = Field(default=None, ge=0, le=5000)
    brand: Optional[str] = Field(default=None, max_length=120)


class EpisodeConfirmRequest(BaseModel):
    items: list[ConfirmItem] = Field(default_factory=list, max_length=32)
    added_items: list[AddedItem] = Field(default_factory=list, max_length=16)


class EpisodeDismissRequest(BaseModel):
    reason: DismissReason = DismissReason.NOT_EATING


class NutritionBlockResponse(BaseModel):
    calories: int = 0
    protein_g: int = 0
    carbs_g: int = 0
    fat_g: int = 0
    fiber_g: int = 0
    sugar_g: int = 0
    sodium_mg: int = 0
    water_ml: int = 0


class EpisodeCartItem(BaseModel):
    index: int
    dish_name: str
    brand: Optional[str] = None
    is_liquid: bool = False
    detection_method: str
    portion_size_start: str = ""
    portion_grams_start: float = 0
    nutrition_source: Optional[str] = None
    food_ref_name: Optional[str] = None
    consumed_fraction: float
    consumed_confidence: float
    consumed_evidence: str = ""
    nutrition_full_portion: NutritionBlockResponse
    nutrition_consumed: NutritionBlockResponse


class EpisodeFrame(BaseModel):
    photo_id: str
    taken_at: str
    url: Optional[str] = None


class EpisodeAnalysisSummary(BaseModel):
    id: str
    provider: str
    model: str
    prompt_version: str
    latency_ms: Optional[int] = None
    cost_usd: Optional[float] = None
    wearer_eating: Optional[bool] = None
    item_count: int = 0
    error: Optional[str] = None


class EpisodeSummary(BaseModel):
    id: str
    state: str
    opened_at: str
    last_food_at: str
    closed_at: Optional[str] = None
    frame_count: int
    wearer_eating: Optional[bool] = None
    wearer_confidence: Optional[float] = None
    item_count: int = 0
    thumbnail_url: Optional[str] = None
    meal_id: Optional[str] = None


class EpisodeConfirmationView(BaseModel):
    """What the wearer actually decided, for read-only display once an
    episode has left `analyzed`. Mirrors the episode_confirmations row."""
    final_items: list[dict] = []
    removed_item_indexes: list[int] = []
    adjusted: bool = False
    dismiss_reason: Optional[str] = None
    confirmed_at: str


class EpisodeDetail(EpisodeSummary):
    frames: list[EpisodeFrame] = []
    cart: list[EpisodeCartItem] = []
    wearer_evidence: str = ""
    episode_notes: str = ""
    provider: Optional[str] = None
    model: Optional[str] = None
    prompt_version: Optional[str] = None
    analyses: list[EpisodeAnalysisSummary] = []
    confirmation: Optional[EpisodeConfirmationView] = None


class EpisodeListResponse(BaseModel):
    episodes: list[EpisodeSummary]
