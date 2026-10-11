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


class EpisodeState(StrEnum):
    """Mirrors the eating_episodes.state DB check constraint.
    Transitions: open -> closed -> analyzed -> confirmed | dismissed."""
    OPEN = "open"
    CLOSED = "closed"
    ANALYZED = "analyzed"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


class AnalysisProvider(StrEnum):
    """Mirrors the episode_analyses.provider DB check constraint."""
    OPENAI = "openai"
    GEMINI = "gemini"


class DismissReason(StrEnum):
    """Mirrors the episode_confirmations.dismiss_reason DB check constraint."""
    NOT_EATING = "not_eating"
    FALSE_POSITIVE = "false_positive"
    DUPLICATE = "duplicate"
    OTHER = "other"
