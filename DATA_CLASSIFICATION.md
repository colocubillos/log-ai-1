# Data Classification

Every field in the database has a classification tier that drives how it is handled.

## Tiers

| Tier | Rules |
|------|-------|
| **Restricted** | Encrypted at rest, never logged, never in error messages, returned only to owning user |
| **Confidential** | RLS-gated, audit-logged, soft-delete only |
| **Internal** | Not exposed to clients beyond need, auto-expire where applicable |
| **Public** | No special handling |

## Field Classifications

### profiles
| Field | Tier |
|-------|------|
| display_name | Restricted |
| height_cm, weight_kg, age | Confidential |
| sex, goal | Confidential |
| calorie_goal, protein_goal_g, carb_goal_g, fat_goal_g | Confidential |
| activity_level, timezone | Public |
| onboarded | Public |

### meals
| Field | Tier |
|-------|------|
| All nutrition fields (calories, macros) | Confidential |
| started_at, closed_at | Confidential |
| state, source | Internal |

### meal_items
| Field | Tier |
|-------|------|
| dish_name | Public |
| brand, portion_size | Public |
| All nutrition fields | Confidential |
| water_ml, is_liquid | Confidential |
| confidence | Internal |
| detection_method | Internal |

### photos
| Field | Tier |
|-------|------|
| storage_path | Internal |
| status | Internal |
| All size/dimension fields | Internal |
| exif_stripped | Internal |

### nutrition_daily
| Field | Tier |
|-------|------|
| date, all total_* fields, score, meal_count | Confidential |

### device_keys, audit_log
| Field | Tier |
|-------|------|
| All fields | Internal |

### coach_messages
| Field | Tier |
|-------|------|
| content | Confidential |
| role | Internal |

## Rules for Adding New Fields
1. Classify before merge — add to this file in the same PR
2. Restricted fields must never appear in logs or error responses
3. Confidential fields require RLS policies
