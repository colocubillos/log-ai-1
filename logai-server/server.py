from flask import Flask, request, jsonify, send_file, Response
import openai
import base64
import json
import os
import io
from datetime import datetime, timezone, timedelta
from pathlib import Path
from PIL import Image, ImageEnhance

app = Flask(__name__)

@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response

client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

DATA_FILE = Path(os.environ.get("DATA_FILE", "/tmp/logai_meals.json"))

meals = []
photo_store = {}   # filename -> (bytes, datetime)
last_detection = {}  # dish_name -> {"timestamp": dt, "portion_eaten_percent": n, "meal_index": i}
last_upload_bytes = None

DUPLICATE_WINDOW_MINUTES = 20
PORTION_INCREASE_THRESHOLD = 15  # percent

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

def clean_dish_name(name):
    return "".join(c if c.isalnum() or c in (' ', '-', '_') else '' for c in name).strip().replace(' ', '_')[:40]

def cleanup_old_photos():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    stale = [f for f, (_, ts) in photo_store.items() if ts < cutoff]
    for f in stale:
        del photo_store[f]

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

@app.route("/")
def dashboard():
    return send_file(os.path.join(os.path.dirname(__file__), "dashboard.html"))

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

@app.route("/upload", methods=["POST"])
def upload_photo():
    if "photo" not in request.files:
        return jsonify({"error": "No photo"}), 400

    global last_upload_bytes
    photo = request.files["photo"]
    image_bytes = photo.read()
    last_upload_bytes = image_bytes
    print(f"Photo received ({len(image_bytes)} bytes)")

    cleanup_old_photos()
    enhanced = enhance_image(image_bytes)
    image_data = base64.b64encode(enhanced).decode("utf-8")

    # STEP 1 — quick YES/NO check with gpt-4o-mini (cheap)
    try:
        step1 = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Is there food or a drink visible in this image? Reply only: YES or NO"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}", "detail": "low"}}
                ]
            }],
            max_tokens=5
        )
        log_tokens("step1", step1.usage)
        answer = step1.choices[0].message.content.strip().upper()
        print(f"Step1 food check: {answer}")
    except Exception as e:
        print(f"Step1 error: {e}")
        return jsonify({"error": str(e)}), 500

    if "YES" not in answer:
        return jsonify({"status": "no_food"})

    # STEP 2 — deep analysis with gpt-4o (only when food confirmed)
    try:
        step2 = client.chat.completions.create(
            model="gpt-4o",
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert nutritionist AI. You always respond with valid JSON only. "
                        "Be precise — only identify what you can clearly see. Do not guess if you are not confident."
                    )
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Analyze this food image carefully and return JSON.\n\n"
                                "RULES:\n"
                                "- Only identify food you can clearly see with confidence >= 80%\n"
                                "- BRAND: Read packaging/labels carefully. If text is blurry, use the packaging "
                                "color, shape, and logo to identify the brand — e.g. red/white can = Coca-Cola, "
                                "brown powder box with rabbit = Nesquik, blue yogurt cup = Oikos, etc. "
                                "Always name the brand if you can identify it visually even without reading text.\n"
                                "- PORTION: Estimate only the portion actually visible (half eaten? full serving?)\n"
                                "- is_liquid: ONLY set to true for beverages you drink from a glass, bottle, or cup — "
                                "water, juice, soda, coffee, tea, milk, smoothie. "
                                "Yogurt, soup, or anything eaten with a spoon/fork is NOT liquid (is_liquid: false)\n"
                                "- If you are not confident enough, set food_detected to false\n\n"
                                "Return ONLY this JSON:\n"
                                "{\n"
                                "  \"food_detected\": true or false,\n"
                                "  \"dish_name\": \"specific name with brand if readable\",\n"
                                "  \"brand\": \"brand name or null\",\n"
                                "  \"calories\": number,\n"
                                "  \"protein_g\": number,\n"
                                "  \"carbs_g\": number,\n"
                                "  \"fats_g\": number,\n"
                                "  \"fiber_g\": number,\n"
                                "  \"sugar_g\": number,\n"
                                "  \"sodium_mg\": number,\n"
                                "  \"water_ml\": ml if beverage else 0,\n"
                                "  \"portion_size\": \"visual description\",\n"
                                "  \"portion_eaten_percent\": 0-100,\n"
                                "  \"is_liquid\": true only for drinkable beverages,\n"
                                "  \"confidence_percent\": number\n"
                                "}"
                            )
                        },
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}", "detail": "high"}}
                    ]
                }
            ],
            max_tokens=600
        )
        log_tokens("step2", step2.usage)
    except Exception as e:
        print(f"Step2 error: {e}")
        return jsonify({"error": str(e)}), 500

    content = step2.choices[0].message.content.strip()
    print(f"GPT analysis: {content}")

    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()

    try:
        result = json.loads(content)
    except Exception:
        return jsonify({"status": "no_food"})

    if not result.get("food_detected") or result.get("confidence_percent", 0) < 80:
        print(f"Low confidence or no food: {result.get('confidence_percent')}%")
        return jsonify({"status": "no_food"})

    dish = result.get("dish_name", "unknown")
    new_portion = result.get("portion_eaten_percent", 100)
    now = datetime.now(timezone.utc)
    window = timedelta(minutes=DUPLICATE_WINDOW_MINUTES)

    if dish in last_detection:
        prev = last_detection[dish]
        age = now - prev["timestamp"]
        if age < window:
            prev_portion = prev.get("portion_eaten_percent", 0)
            portion_increase = new_portion - prev_portion
            if portion_increase >= PORTION_INCREASE_THRESHOLD:
                # Significant portion increase — update in place proportionally
                idx = prev["meal_index"]
                if 0 <= idx < len(meals):
                    old_cal = meals[idx]["data"].get("calories", 0) or 0
                    scale = new_portion / prev_portion if prev_portion > 0 else 1
                    result["calories"] = round(old_cal * scale)
                    meals[idx]["data"] = result
                    meals[idx]["timestamp"] = utcnow_iso()
                    last_detection[dish]["portion_eaten_percent"] = new_portion
                    last_detection[dish]["timestamp"] = now
                    save_meals()
                    print(f"Updated: {dish} portion {prev_portion}% -> {new_portion}% ({old_cal} -> {result['calories']} cal)")
                    return jsonify({"status": "updated", "meal": meals[idx]})
            else:
                print(f"Duplicate skip: {dish} (portion +{portion_increase}% < {PORTION_INCREASE_THRESHOLD}%)")
                return jsonify({"status": "duplicate"})

    ts = now.strftime("%Y%m%d_%H%M%S")
    filename = f"{ts}_{clean_dish_name(dish)}.jpg"
    photo_store[filename] = (image_bytes, now)

    meal = {"timestamp": utcnow_iso(), "photo_filename": filename, "data": result}
    meals.append(meal)
    last_detection[dish] = {
        "timestamp": now,
        "portion_eaten_percent": new_portion,
        "meal_index": len(meals) - 1
    }
    save_meals()
    print(f"Logged: {dish} - {result.get('calories')} cal")
    return jsonify({"status": "saved", "meal": meal})

@app.route("/meals", methods=["GET"])
def get_meals():
    return jsonify(meals)

@app.route("/meals/add", methods=["POST"])
def add_meal_manual():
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
    meals.append(meal)
    save_meals()
    return jsonify({"status": "added", "meal": meal})

@app.route("/meals/delete", methods=["POST"])
def delete_meal():
    ts = request.json.get("timestamp") if request.json else None
    if not ts:
        return jsonify({"error": "timestamp required"}), 400
    before = len(meals)
    idx = next((i for i, m in enumerate(meals) if m["timestamp"] == ts), None)
    if idx is None:
        return jsonify({"error": "not found"}), 404
    dish = meals[idx]["data"].get("dish_name")
    meals.pop(idx)
    # Rebuild last_detection indices after removal
    if dish and dish in last_detection:
        del last_detection[dish]
    for i, m in enumerate(meals):
        d = m["data"].get("dish_name")
        if d and d in last_detection:
            last_detection[d]["meal_index"] = i
    save_meals()
    print(f"Deleted meal at index {idx} (was {before} meals, now {len(meals)})")
    return jsonify({"status": "deleted"})

@app.route("/today", methods=["GET"])
def get_today():
    today = datetime.now(timezone.utc).date().isoformat()
    today_meals = [m for m in meals if m["timestamp"].startswith(today)]
    liquids = [m for m in today_meals if m["data"].get("is_liquid")]
    return jsonify({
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
    })

@app.route("/photos", methods=["GET"])
def list_photos():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    recent = sorted(f for f, (_, ts) in photo_store.items() if ts >= cutoff)
    return jsonify(recent)

@app.route("/photos/<filename>", methods=["GET"])
def get_photo(filename):
    if filename not in photo_store:
        return jsonify({"error": "Not found"}), 404
    return Response(photo_store[filename][0], mimetype="image/jpeg")

@app.route("/debug_photo", methods=["GET"])
def debug_photo():
    if not last_upload_bytes:
        return jsonify({"error": "No photo received yet"}), 404
    return Response(last_upload_bytes, mimetype="image/jpeg")

@app.route("/gallery", methods=["GET"])
def gallery():
    return send_file(os.path.join(os.path.dirname(__file__), "gallery.html"))

load_meals()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
