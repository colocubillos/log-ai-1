from enum import StrEnum


class MealState(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class MealSource(StrEnum):
    NECKLACE = "necklace"
    PHONE = "phone"
    MANUAL = "manual"
    WEB = "web"


class PhotoStatus(StrEnum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    COMPLETE = "complete"
    FAILED = "failed"


class Sex(StrEnum):
    """Mirrors the profiles.sex DB check constraint."""
    MALE = "male"
    FEMALE = "female"


class ActivityLevel(StrEnum):
    SEDENTARY = "sedentary"
    LIGHT = "light"
    MODERATE = "moderate"
    ACTIVE = "active"
    VERY_ACTIVE = "very_active"


class Goal(StrEnum):
    LOSE_WEIGHT = "lose_weight"
    GAIN_MUSCLE = "gain_muscle"
    BODY_RECOMP = "body_recomp"
    MAINTAIN = "maintain"
    IMPROVE_HEALTH = "improve_health"
