from flask import Flask, request, jsonify, send_file, Response
import openai
import base64
import bcrypt
import json
import os
import secrets
import io
from datetime import datetime, timezone, timedelta
from pathlib import Path
from PIL import Image, ImageEnhance

app = Flask(__name__)

@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return response

client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

DATA_FILE = Path(os.environ.get("DATA_FILE", "/tmp/logai_meals.json"))
USERS_FILE = Path(os.environ.get("USERS_FILE", "/tmp/logai_users.json"))

# Global (necklace-without-app / backwards compatible) state
meals = []
photo_store = {}   # filename -> (bytes, datetime)
last_detection = {}  # dish_name -> {"timestamp": dt, "portion_eaten_percent": n, "meal_index": i}
last_upload_bytes = None

# Closed system — exactly these two accounts, no open registration.
FIXED_USERS = {"colo": "1234", "rishi": "1234"}

# Each necklace carries a fixed device key so its uploads land in the right
# account. This is independent of app/dashboard login tokens (which rotate on
# every login), so the collar keeps posting to its owner no matter what.
DEVICE_KEYS = {
    "colo-necklace-7f3a9c2e": "colo",
    "rishi-necklace-2b8e4d1a": "rishi",
}

# A necklace with no owner key broadcasts its photos into these demo accounts,
# so a single collar can populate every dashboard at once. A collar flashed
# with a specific device key still goes only to that owner.
BROADCAST_USERS = ["colo", "rishi"]

# Per-user state, keyed by username. Meals persist inside users.json; photos and
# dedup state are in-memory only (mirrors how the global photo_store already behaves).
users = {}
photos_by_user = {}          # username -> {filename: (bytes, datetime)}
last_detection_by_user = {}  # username -> {dish_name -> {...}}
battery_levels = {}          # username -> level
last_battery_level = None
last_upload_by_user = {}     # username -> datetime of last photo upload (for online status)
last_upload_at = None        # global (necklace-without-owner) last upload time

DUPLICATE_WINDOW_MINUTES = 20
PORTION_INCREASE_THRESHOLD = 15  # percent

ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}

def load_meals():
    if not DATA_FILE.exists():
        return
    try:
        saved = json.loads(DATA_FILE.read_text())
        meals.extend(saved.get("meals", []))
        for i, m in enumerate(meals):
            dish = m["data"].get("dish_name")
            if dish:
                try:
                    ts = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00"))
                except Exception:
                    ts = datetime.now(timezone.utc)
                last_detection[dish] = {
                    "timestamp": ts,
                    "portion_eaten_percent": m["data"].get("portion_eaten_percent", 100),
                    "meal_index": i
                }
        print(f"Loaded {len(meals)} meals from {DATA_FILE}")
    except Exception as e:
        print(f"Could not load meals: {e}")

def save_meals():
    try:
        DATA_FILE.write_text(json.dumps({"meals": meals}))
    except Exception as e:
        print(f"Could not save meals: {e}")

def load_users():
    if not USERS_FILE.exists():
        return
    try:
        users.update(json.loads(USERS_FILE.read_text()))
        print(f"Loaded {len(users)} users from {USERS_FILE}")
    except Exception as e:
        print(f"Could not load users: {e}")

def save_users():
    try:
        USERS_FILE.write_text(json.dumps(users))
    except Exception as e:
        print(f"Could not save users: {e}")

def seed_fixed_users():
    """The only two accounts this app will ever have. Fills in placeholder
    profile fields — the app sends real values via /profile the first time
    each person logs in and completes onboarding."""
    changed = False
    for username, password in FIXED_USERS.items():
        if username not in users:
            users[username] = {
                "username": username,
                "password_hash": bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8"),
                "name": username.capitalize(),
                "age": 0,
                "weight_kg": 0,
                "height_cm": 0,
                "sex": "male",
                "activity_level": "sedentary",
                "goal": "maintain",
                "bmr": 0,
                "tdee": 0,
                "calorie_goal": 0,
                "protein_goal_g": 0,
                "carbs_goal_g": 0,
                "fats_goal_g": 0,
                "onboarded": False,
                "token": None,
                "meals": [],
                "created_at": utcnow_iso(),
            }
            changed = True
    if changed:
        save_users()

def clean_dish_name(name):
    return "".join(c if c.isalnum() or c in (' ', '-', '_') else '' for c in name).strip().replace(' ', '_')[:40]

def cleanup_old_photos(store):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    stale = [f for f, (_, ts) in store.items() if ts < cutoff]
    for f in stale:
        del store[f]

def utcnow_iso():
    return datetime.now(timezone.utc).isoformat()

def enhance_image(image_bytes):
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img = ImageEnhance.Sharpness(img).enhance(3.0)
        img = ImageEnhance.Contrast(img).enhance(1.8)
        img = ImageEnhance.Brightness(img).enhance(1.1)  # subtle — over-brightening washes out brand colors
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=95)
        return buf.getvalue()
    except Exception:
        return image_bytes

def log_tokens(step, usage):
    print(f"[tokens] {step}: prompt={usage.prompt_tokens} completion={usage.completion_tokens} total={usage.total_tokens}")

def calculate_goals(sex, weight_kg, height_cm, age, activity_level, goal):
    """Mifflin-St Jeor BMR -> TDEE -> goal-adjusted calorie & macro targets."""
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
        # Build muscle + lose fat at once needs a modest deficit (not a surplus) with
        # protein at the high end — there's no realistic way to do both with a surplus.
        calorie_goal = tdee - 250
        protein_per_kg = 2.2
    else:  # maintain / improve_health
        calorie_goal = tdee
        protein_per_kg = 1.6

    calorie_goal = max(calorie_goal, 1200)
    protein_g = weight_kg * protein_per_kg
    fats_g = (calorie_goal * 0.25) / 9
    carbs_g = max((calorie_goal - protein_g * 4 - fats_g * 9) / 4, 0)

    return {
        "bmr": round(bmr),
        "tdee": round(tdee),
        "calorie_goal": round(calorie_goal),
        "protein_goal_g": round(protein_g),
        "carbs_goal_g": round(carbs_g),
        "fats_goal_g": round(fats_g),
    }

GOAL_FIELDS = ["bmr", "tdee", "calorie_goal", "protein_goal_g", "carbs_goal_g", "fats_goal_g"]

def estimate_goals_with_ai(sex, weight_kg, height_cm, age, activity_level, goal):
    """Mifflin-St Jeor gives a reference calc; GPT personalizes it for this person's
    goal/activity nuance. Falls back to the plain formula if the AI call fails or
    returns something unusable, so registration/profile updates never break."""
    formula = calculate_goals(sex, weight_kg, height_cm, age, activity_level, goal)
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert sports dietitian AI. You always respond with valid JSON only — "
                        "concrete integer gram/kcal values, never ranges, never vague language like "
                        "'around' or 'approximately'. Stay within safe, evidence-based ranges: never below "
                        "1200 kcal/day, never above 1.0g protein per pound of bodyweight, and never a "
                        "deficit deeper than ~20% below TDEE (deeper cuts risk muscle loss, which defeats "
                        "muscle-building goals)."
                    )
                },
                {
                    "role": "user",
                    "content": (
                        f"Person: {sex}, {age} years old, {weight_kg}kg, {height_cm}cm, "
                        f"activity level '{activity_level}', goal '{goal}'.\n\n"
                        f"Mifflin-St Jeor reference calc: BMR={formula['bmr']} kcal, TDEE={formula['tdee']} kcal, "
                        f"calorie_goal={formula['calorie_goal']}, protein_goal_g={formula['protein_goal_g']}, "
                        f"carbs_goal_g={formula['carbs_goal_g']}, fats_goal_g={formula['fats_goal_g']}.\n\n"
                        "Use that as your baseline and make small, realistic adjustments for this specific "
                        "goal and activity level:\n"
                        "- lose_weight: moderate deficit, protein high enough to preserve muscle\n"
                        "- gain_muscle: calorie surplus, high protein\n"
                        "- body_recomp (building muscle while leaning out at the same time): a MODEST "
                        "deficit (not a surplus — there is no realistic way to do both with a surplus), "
                        "protein at the high end (~2.0-2.2g/kg) to protect and build muscle through the cut\n"
                        "- maintain / improve_health: maintenance calories, balanced macros\n\n"
                        "Return ONLY this JSON with concrete integers — no ranges:\n"
                        "{\"bmr\": number, \"tdee\": number, \"calorie_goal\": number, "
                        "\"protein_goal_g\": number, \"carbs_goal_g\": number, \"fats_goal_g\": number}"
                    )
                }
            ],
            max_tokens=200,
        )
        result = json.loads(response.choices[0].message.content)
        if all(isinstance(result.get(k), (int, float)) for k in GOAL_FIELDS):
            return {k: round(result[k]) for k in GOAL_FIELDS}
        print(f"AI goal estimate missing fields, using formula fallback: {result}")
    except Exception as e:
        print(f"AI goal estimation failed, using formula fallback: {e}")
    return formula

def public_user(user):
    return {k: v for k, v in user.items() if k not in ("password_hash", "token", "meals")}

def get_auth_token():
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    # Also accept the token as a ?t= query param, so <img src> tags (which can't
    # send an Authorization header) can still load a user's private photos.
    q = request.args.get("t") or request.args.get("token")
    if q:
        return q.strip()
    return auth.strip() or None

def find_user_by_token(token):
    for u in users.values():
        if u.get("token") and u["token"] == token:
            return u
    return None

def build_last_detection(meals_list):
    ld = {}
    for i, m in enumerate(meals_list):
        dish = m["data"].get("dish_name")
        if dish:
            try:
                ts = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00"))
            except Exception:
                ts = datetime.now(timezone.utc)
            ld[dish] = {
                "timestamp": ts,
                "portion_eaten_percent": m["data"].get("portion_eaten_percent", 100),
                "meal_index": i
            }
    return ld

def scope_tuple(user):
    """(meals_list, photo_store, last_detection, save_fn) for a user, or the global store if None."""
    if user is None:
        return meals, photo_store, last_detection, save_meals
    username = user["username"]
    if username not in last_detection_by_user:
        last_detection_by_user[username] = build_last_detection(user["meals"])
    return user["meals"], photos_by_user.setdefault(username, {}), last_detection_by_user[username], save_users

def log_meal_for_scope(meals_list, last_det, save_fn, result, photo_filename, now):
    """Apply duplicate-detection + append/update for ONE account's store.
    Returns (status, meal_or_None). result is copied so accounts don't share state."""
    dish = result.get("dish_name", "unknown")
    new_portion = result.get("portion_eaten_percent", 100)
    window = timedelta(minutes=DUPLICATE_WINDOW_MINUTES)

    if dish in last_det:
        prev = last_det[dish]
        if now - prev["timestamp"] < window:
            prev_portion = prev.get("portion_eaten_percent", 0)
            portion_increase = new_portion - prev_portion
            if portion_increase >= PORTION_INCREASE_THRESHOLD:
                idx = prev["meal_index"]
                if 0 <= idx < len(meals_list):
                    old_cal = meals_list[idx]["data"].get("calories", 0) or 0
                    scale = new_portion / prev_portion if prev_portion > 0 else 1
                    updated = dict(result)
                    updated["calories"] = round(old_cal * scale)
                    meals_list[idx]["data"] = updated
                    meals_list[idx]["timestamp"] = utcnow_iso()
                    last_det[dish]["portion_eaten_percent"] = new_portion
                    last_det[dish]["timestamp"] = now
                    save_fn()
                    return "updated", meals_list[idx]
                return "duplicate", None
            return "duplicate", None

    meal = {"timestamp": utcnow_iso(), "photo_filename": photo_filename, "data": dict(result)}
    meals_list.append(meal)
    last_det[dish] = {"timestamp": now, "portion_eaten_percent": new_portion, "meal_index": len(meals_list) - 1}
    save_fn()
    return "saved", meal

def get_scope():
    """Resolve (meals_list, photo_store, last_detection, save_fn, user) for the current request.

    Authenticated requests get their own user's data. No/invalid token falls back to
    the global store so the necklace keeps working without the app (backwards compatible).
    """
    token = get_auth_token()
    user = find_user_by_token(token) if token else None
    if user is None and token and token in DEVICE_KEYS:
        user = users.get(DEVICE_KEYS[token])  # necklace posting on behalf of its owner
    if user is not None:
        username = user["username"]
        if username not in last_detection_by_user:
            last_detection_by_user[username] = build_last_detection(user["meals"])
        photo_store_scope = photos_by_user.setdefault(username, {})
        return user["meals"], photo_store_scope, last_detection_by_user[username], save_users, user
    return meals, photo_store, last_detection, save_meals, None

@app.route("/")
def dashboard():
    return send_file(os.path.join(os.path.dirname(__file__), "dashboard.html"))

@app.route("/ble")
def ble_relay():
    # Web Bluetooth relay page — opened in the Bluefy browser on iPhone.
    # Connects to the collar over BLE and forwards photos to /upload.
    return send_file(os.path.join(os.path.dirname(__file__), "ble.html"))

capture_requested = False

@app.route("/capture", methods=["POST"])
def request_capture():
    global capture_requested
    capture_requested = True
    return jsonify({"status": "capture requested"})

@app.route("/check_capture", methods=["GET"])
def check_capture():
    global capture_requested
    if capture_requested:
        capture_requested = False
        return jsonify({"capture": True})
    return jsonify({"capture": False})

@app.route("/login", methods=["POST"])
def login():
    data = request.json or {}
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    user = users.get(username)
    if not user or not bcrypt.checkpw(password.encode("utf-8"), user["password_hash"].encode("utf-8")):
        return jsonify({"error": "Invalid username or password"}), 401

    token = secrets.token_urlsafe(32)
    user["token"] = token
    save_users()
    print(f"Login: {username}")
    return jsonify({"token": token, "user": public_user(user)})

@app.route("/logout", methods=["POST"])
def logout():
    token = get_auth_token()
    user = find_user_by_token(token) if token else None
    if user:
        user["token"] = None
        save_users()
    return jsonify({"status": "logged_out"})

@app.route("/profile", methods=["POST"])
def update_profile():
    token = get_auth_token()
    user = find_user_by_token(token) if token else None
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json or {}
    try:
        if "name" in data:
            user["name"] = data["name"]
        if "age" in data:
            user["age"] = int(data["age"])
        if "weight_kg" in data:
            user["weight_kg"] = float(data["weight_kg"])
        if "height_cm" in data:
            user["height_cm"] = float(data["height_cm"])
        if "sex" in data:
            user["sex"] = data["sex"]
        if "activity_level" in data:
            user["activity_level"] = data["activity_level"]
        if "goal" in data:
            user["goal"] = data["goal"]
    except (TypeError, ValueError):
        return jsonify({"error": "age, weight_kg, and height_cm must be numbers"}), 400

    goals = estimate_goals_with_ai(user["sex"], user["weight_kg"], user["height_cm"], user["age"], user["activity_level"], user["goal"])
    user.update(goals)
    user["onboarded"] = True
    save_users()
    return jsonify({"user": public_user(user)})

# Lower = catches more food (fewer misses). The gallery + manual-add cover the rest.
CONFIDENCE_MIN = 55

FOOD_SYSTEM = (
    "You are an expert nutrition AI that recognizes packaged food brands worldwide — "
    "including local/regional brands in any country, not only US ones. You always respond "
    "with valid JSON only: concrete integer values, no ranges, no vague words. "
    "Report only what you can actually see."
)

FOOD_PROMPT = (
    "This photo is from a chest-worn camera looking at the food in front of the person. "
    "Identify what they are eating or drinking and give accurate nutrition for the portion "
    "that is actually visible.\n\n"
    "HOW TO ANALYZE:\n"
    "1) PACKAGING FIRST: look for any wrapper, bottle, can, box, cup, or label — even partly "
    "visible. Read the brand and product name. If the text is unclear, use the colors, logo, and "
    "package shape to identify the product. When you recognize a specific product, use that "
    "product's real nutrition facts for the amount shown.\n"
    "2) NO PACKAGING: identify the dish and estimate the portion by comparing it to the plate, "
    "hand, or utensils in the frame. Note the preparation (grilled vs fried, with or without sauce).\n"
    "3) PORTION: judge how much is really there and how much is left (full, half, almost done). "
    "Count calories only for the visible portion, not a whole package or a default serving.\n"
    "4) The camera angle is from the chest (above/side), not a clean product shot — judge the real "
    "amount in front of the person. Report only what you can see with reasonable confidence; if it "
    "truly isn't food, set food_detected to false.\n\n"
    "Return ONLY this JSON, nothing else:\n"
    "{\n"
    '  "food_detected": true or false,\n'
    '  "dish_name": "brand + product if packaged, otherwise a specific descriptive name",\n'
    '  "brand": "brand name or null",\n'
    '  "calories": integer,\n'
    '  "protein_g": integer,\n'
    '  "carbs_g": integer,\n'
    '  "fats_g": integer,\n'
    '  "fiber_g": integer,\n'
    '  "sugar_g": integer,\n'
    '  "sodium_mg": integer,\n'
    '  "water_ml": integer ml if a drink else 0,\n'
    '  "portion_size": "short description of what is visible",\n'
    '  "portion_eaten_percent": 0-100,\n'
    '  "servings": number of servings visible,\n'
    '  "is_liquid": true only for a drinkable beverage,\n'
    '  "confidence_percent": integer,\n'
    '  "detection_method": "packaged_brand" or "visual_estimate"\n'
    "}"
)

def run_food_analysis(image_bytes):
    """gpt-4o detailed food analysis using FOOD_PROMPT. Returns parsed dict or None."""
    enhanced = enhance_image(image_bytes)
    image_data = base64.b64encode(enhanced).decode("utf-8")
    resp = client.chat.completions.create(
        model="gpt-4o",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": FOOD_SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": FOOD_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}", "detail": "high"}}
            ]}
        ],
        max_tokens=600
    )
    log_tokens("step2", resp.usage)
    content = resp.choices[0].message.content.strip()
    print(f"GPT analysis: {content}")
    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()
    try:
        return json.loads(content)
    except Exception:
        return None

def analyze_food(image_bytes, skip_food_check=False):
    """Two-step analysis: a cheap gpt-4o-mini food check, then the detailed gpt-4o
    pass. Returns the parsed result dict, or None if there is no food. Set
    skip_food_check=True (manual add) to force the detailed pass."""
    if not skip_food_check:
        enhanced = enhance_image(image_bytes)
        image_data = base64.b64encode(enhanced).decode("utf-8")
        step1 = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Is there any food or drink visible in this image? Reply only: YES or NO"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}", "detail": "low"}}
                ]
            }],
            max_tokens=5
        )
        log_tokens("step1", step1.usage)
        answer = step1.choices[0].message.content.strip().upper()
        print(f"Step1 food check: {answer}")
        if "YES" not in answer:
            return None
    return run_food_analysis(image_bytes)

@app.route("/upload", methods=["POST"])
def upload_photo():
    if "photo" not in request.files:
        return jsonify({"error": "No photo"}), 400

    token = get_auth_token()
    owner = find_user_by_token(token) if token else None
    if owner is None and token and token in DEVICE_KEYS:
        owner = users.get(DEVICE_KEYS[token])
    # A necklace with a known owner fills that account only. An owner-less
    # necklace (no/invalid key) broadcasts to the demo accounts, so this single
    # collar populates every dashboard at once.
    targets = [owner] if owner is not None else ([users[u] for u in BROADCAST_USERS if u in users] or [None])

    global last_upload_bytes, last_upload_at
    last_upload_at = datetime.now(timezone.utc)  # any photo (food or not) marks the necklace "online"
    photo = request.files["photo"]
    image_bytes = photo.read()
    last_upload_bytes = image_bytes
    # Keep EVERY photo (food or not) as the gallery/archive, in every target account.
    photo_filename = last_upload_at.strftime("%Y%m%d_%H%M%S_%f") + ".jpg"
    for u in targets:
        _, ps, _, _ = scope_tuple(u)
        cleanup_old_photos(ps)
        ps[photo_filename] = (image_bytes, last_upload_at)
        if u:
            last_upload_by_user[u["username"]] = last_upload_at

    names = ", ".join(u["username"] if u else "global" for u in targets)
    print(f"Photo received ({len(image_bytes)} bytes) -> {names}")
    try:
        result = analyze_food(image_bytes)
    except Exception as e:
        print(f"Analysis error: {e}")
        return jsonify({"error": str(e)}), 500

    if not result or not result.get("food_detected") or result.get("confidence_percent", 0) < CONFIDENCE_MIN:
        print(f"No food / low confidence: {result.get('confidence_percent') if result else None}")
        return jsonify({"status": "no_food"})

    # Log the meal into every target account (duplicate-detection handled per account).
    now = datetime.now(timezone.utc)
    status, meal = "no_food", None
    for u in targets:
        meals_list, _, last_det, save_fn = scope_tuple(u)
        status, meal = log_meal_for_scope(meals_list, last_det, save_fn, result, photo_filename, now)
    print(f"Logged: {result.get('dish_name')} - {result.get('calories')} cal -> {names}")
    return jsonify({"status": status, "meal": meal}) if meal else jsonify({"status": status})

@app.route("/meals", methods=["GET"])
def get_meals():
    meals_list, _, _, _, _ = get_scope()
    return jsonify(meals_list)

@app.route("/meals/add", methods=["POST"])
def add_meal_manual():
    meals_list, _, _, save_fn, _ = get_scope()
    data = request.json or {}
    meal = {
        "timestamp": utcnow_iso(),
        "photo_filename": None,
        "data": {
            "food_detected": True,
            "dish_name": data.get("dish_name", "manual entry"),
            "brand": data.get("brand", None),
            "calories": data.get("calories", 0),
            "protein_g": data.get("protein_g", 0),
            "carbs_g": data.get("carbs_g", 0),
            "fats_g": data.get("fats_g", 0),
            "fiber_g": data.get("fiber_g", 0),
            "sugar_g": data.get("sugar_g", 0),
            "sodium_mg": data.get("sodium_mg", 0),
            "water_ml": data.get("water_ml", 0),
            "portion_size": data.get("portion_size", "manual"),
            "portion_eaten_percent": 100,
            "is_liquid": data.get("is_liquid", False),
            "confidence_percent": 100
        }
    }
    meals_list.append(meal)
    save_fn()
    return jsonify({"status": "added", "meal": meal})

@app.route("/meals/delete", methods=["POST"])
def delete_meal():
    meals_list, _, last_det, save_fn, _ = get_scope()
    ts = request.json.get("timestamp") if request.json else None
    if not ts:
        return jsonify({"error": "timestamp required"}), 400
    before = len(meals_list)
    idx = next((i for i, m in enumerate(meals_list) if m["timestamp"] == ts), None)
    if idx is None:
        return jsonify({"error": "not found"}), 404
    dish = meals_list[idx]["data"].get("dish_name")
    meals_list.pop(idx)
    # Rebuild last_detection indices after removal
    if dish and dish in last_det:
        del last_det[dish]
    for i, m in enumerate(meals_list):
        d = m["data"].get("dish_name")
        if d and d in last_det:
            last_det[d]["meal_index"] = i
    save_fn()
    print(f"Deleted meal at index {idx} (was {before} meals, now {len(meals_list)})")
    return jsonify({"status": "deleted"})

@app.route("/today", methods=["GET"])
def get_today():
    meals_list, _, _, _, user = get_scope()
    today = datetime.now(timezone.utc).date().isoformat()
    today_meals = [m for m in meals_list if m["timestamp"].startswith(today)]
    liquids = [m for m in today_meals if m["data"].get("is_liquid")]
    response = {
        "date": today,
        "total_calories": sum(m["data"].get("calories") or 0 for m in today_meals),
        "total_protein_g": sum(m["data"].get("protein_g") or 0 for m in today_meals),
        "total_carbs_g": sum(m["data"].get("carbs_g") or 0 for m in today_meals),
        "total_fats_g": sum(m["data"].get("fats_g") or 0 for m in today_meals),
        "total_water_ml": sum(m["data"].get("water_ml") or 0 for m in today_meals),
        "total_liquids": [
            {"name": m["data"].get("dish_name"), "water_ml": m["data"].get("water_ml", 0), "calories": m["data"].get("calories", 0)}
            for m in liquids
        ],
        "meals": today_meals
    }
    if user:
        response["user"] = {"name": user["name"]}
        response["goals"] = {
            "calorie_goal": user["calorie_goal"],
            "protein_goal_g": user["protein_goal_g"],
            "carbs_goal_g": user["carbs_goal_g"],
            "fats_goal_g": user["fats_goal_g"],
            "water_goal_ml": 2000,
        }
    ref = last_upload_by_user.get(user["username"]) if user else last_upload_at
    response["last_upload_seconds_ago"] = int((datetime.now(timezone.utc) - ref).total_seconds()) if ref else None
    return jsonify(response)

@app.route("/photos", methods=["GET"])
def list_photos():
    _, photo_store_scope, _, _, _ = get_scope()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    recent = sorted(f for f, (_, ts) in photo_store_scope.items() if ts >= cutoff)
    return jsonify(recent)

@app.route("/photos/<filename>", methods=["GET"])
def get_photo(filename):
    _, photo_store_scope, _, _, _ = get_scope()
    if filename not in photo_store_scope:
        return jsonify({"error": "Not found"}), 404
    return Response(photo_store_scope[filename][0], mimetype="image/jpeg")

@app.route("/photos/<filename>/log", methods=["POST"])
def log_photo_manually(filename):
    """Manually add a gallery photo the auto-detection missed. Re-analyzes the
    stored image (forced) and appends the meal to the current user's day."""
    meals_list, photo_store_scope, _, save_fn, _ = get_scope()
    if filename not in photo_store_scope:
        return jsonify({"error": "Not found"}), 404
    image_bytes = photo_store_scope[filename][0]
    try:
        result = run_food_analysis(image_bytes)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    if not result or not result.get("food_detected"):
        return jsonify({"status": "no_food"})
    result["portion_eaten_percent"] = result.get("portion_eaten_percent", 100)
    meal = {"timestamp": utcnow_iso(), "photo_filename": filename, "data": result}
    meals_list.append(meal)
    save_fn()
    print(f"Manually logged {filename}: {result.get('dish_name')}")
    return jsonify({"status": "saved", "meal": meal})

@app.route("/history", methods=["GET"])
def get_history():
    """Per-day totals (no photos) for the History tab."""
    meals_list, _, _, _, _ = get_scope()
    days = {}
    for m in meals_list:
        day = (m.get("timestamp") or "")[:10]
        if not day:
            continue
        d = days.setdefault(day, {"date": day, "calories": 0, "protein_g": 0, "carbs_g": 0, "fats_g": 0, "meals": 0})
        data = m["data"]
        d["calories"] += data.get("calories") or 0
        d["protein_g"] += data.get("protein_g") or 0
        d["carbs_g"] += data.get("carbs_g") or 0
        d["fats_g"] += data.get("fats_g") or 0
        d["meals"] += 1
    out = [days[k] for k in sorted(days.keys(), reverse=True)]  # newest first
    return jsonify(out)

@app.route("/battery", methods=["GET"])
def get_battery():
    _, _, _, _, user = get_scope()
    level = battery_levels.get(user["username"], last_battery_level) if user else last_battery_level
    return jsonify({"level": level})

@app.route("/battery", methods=["POST"])
def set_battery():
    global last_battery_level
    data = request.json or {}
    level = data.get("level")
    if level is None:
        return jsonify({"error": "level required"}), 400
    _, _, _, _, user = get_scope()
    if user:
        battery_levels[user["username"]] = level
    last_battery_level = level
    return jsonify({"status": "ok"})

@app.route("/debug_photo", methods=["GET"])
def debug_photo():
    if not last_upload_bytes:
        return jsonify({"error": "No photo received yet"}), 404
    return Response(last_upload_bytes, mimetype="image/jpeg")

@app.route("/gallery", methods=["GET"])
def gallery():
    return send_file(os.path.join(os.path.dirname(__file__), "gallery.html"))

load_meals()
load_users()
seed_fixed_users()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
