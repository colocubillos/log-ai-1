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

# TODO: Add user authentication here
# Each user will have their own meals[] and photos/ folder
# Login will use email + password stored in a database
# Sessions will be managed with Flask-Login

DATA_FILE = Path(os.environ.get("DATA_FILE", "/tmp/logai_meals.json"))

meals = []
photo_store = {}   # filename -> (bytes, datetime), kept in memory (Railway ephemeral filesystem)
last_detection = {}  # dish_name -> {"timestamp": dt, "portion_eaten_percent": n, "meal_index": i}
last_upload_bytes = None  # last raw image received, for debugging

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

MULTI_PORTION_FOODS = ["pizza","donut","burger","sandwich","taco","sushi","dumpling","wing","nugget","cookie","brownie","muffin","cupcake","slice","roll","pancake","waffle"]

def is_multi_portion(dish_name):
    return any(food in dish_name.lower() for food in MULTI_PORTION_FOODS)

def clean_dish_name(name):
    return "".join(c if c.isalnum() or c in (' ', '-', '_') else '' for c in name).strip().replace(' ', '_')[:40]

def cleanup_old_photos():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    stale = [f for f, (_, ts) in photo_store.items() if ts < cutoff]
    for f in stale:
        del photo_store[f]

def utcnow_iso():
    return datetime.now(timezone.utc).isoformat()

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

    # Enhance image before sending to GPT: sharpen, boost contrast and brightness
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img = ImageEnhance.Sharpness(img).enhance(2.5)
        img = ImageEnhance.Contrast(img).enhance(1.5)
        img = ImageEnhance.Brightness(img).enhance(1.3)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        image_bytes_enhanced = buf.getvalue()
    except Exception:
        image_bytes_enhanced = image_bytes

    image_data = base64.b64encode(image_bytes_enhanced).decode("utf-8")
    print(f"Photo received ({len(image_bytes)} bytes) - analyzing...")

    cleanup_old_photos()

    try:
        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "You are a precise food recognition and nutrition AI.\n\n"
                            "TASK: Analyze this image and identify any food or drink present.\n\n"
                            "BRAND DETECTION: Carefully read any text, logos, or packaging visible. "
                            "If you can identify the brand, use its exact official nutritional information.\n\n"
                            "ACCURACY RULES:\n"
                            "- Only detect food/drink you are genuinely confident about (confidence >= 70%)\n"
                            "- If you see packaging, read the brand name carefully before estimating macros\n"
                            "- Estimate the exact portion visible, not a full serving if only part is shown\n"
                            "- If the image is unclear but you can still identify the food type, proceed\n"
                            "- Set food_detected to false ONLY if there is truly no food or drink visible\n\n"
                            "Respond ONLY with valid JSON:\n"
                            "{\"food_detected\": true, \"dish_name\": \"specific name, include brand if readable\", "
                            "\"brand\": \"exact brand name or null\", \"calories\": number, \"protein_g\": number, "
                            "\"carbs_g\": number, \"fats_g\": number, \"fiber_g\": number, \"sugar_g\": number, "
                            "\"sodium_mg\": number, \"water_ml\": number, \"portion_size\": \"detailed description\", "
                            "\"portion_eaten_percent\": number, \"servings\": number, \"confidence_percent\": number, "
                            "\"is_liquid\": true or false}\n"
                            "or {\"food_detected\": false}"
                        )
                    },
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
                ]
            }],
            max_tokens=600
        )
    except Exception as e:
        print(f"OpenAI error: {e}")
        return jsonify({"error": str(e)}), 500

    content = response.choices[0].message.content.strip()
    print("GPT:", content)

    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()

    try:
        result = json.loads(content)
    except Exception:
        result = {"food_detected": False}

    if result.get("food_detected") and result.get("confidence_percent", 0) >= 70:
        dish = result.get("dish_name", "unknown")
        new_portion = result.get("portion_eaten_percent", 100)
        now = datetime.now(timezone.utc)
        window = timedelta(minutes=2 if is_multi_portion(dish) else 30)

        if dish in last_detection:
            prev = last_detection[dish]
            age = now - prev["timestamp"]
            if age < window:
                prev_portion = prev.get("portion_eaten_percent", 0)
                if new_portion > prev_portion:
                    # Still eating the same dish — update in place
                    idx = prev["meal_index"]
                    if 0 <= idx < len(meals):
                        meals[idx]["data"] = result
                        meals[idx]["timestamp"] = utcnow_iso()
                        last_detection[dish]["portion_eaten_percent"] = new_portion
                        last_detection[dish]["timestamp"] = now
                        save_meals()
                        print(f"Updated: {dish} portion {prev_portion}% -> {new_portion}%")
                        return jsonify({"status": "updated", "meal": meals[idx]})
                else:
                    print(f"Duplicate: {dish} - skipping")
                    return jsonify({"status": "duplicate"})

        ts = now.strftime("%Y%m%d_%H%M%S")
        safe_dish = clean_dish_name(dish)
        filename = f"{ts}_{safe_dish}.jpg"
        photo_store[filename] = (image_bytes, now)

        meal = {
            "timestamp": utcnow_iso(),
            "photo_filename": filename,
            "data": result
        }
        meals.append(meal)
        last_detection[dish] = {
            "timestamp": now,
            "portion_eaten_percent": new_portion,
            "meal_index": len(meals) - 1
        }
        save_meals()
        print(f"Logged: {dish} - {result.get('calories')} cal")
        return jsonify({"status": "saved", "meal": meal})
    else:
        print("No food in analysis result")
        return jsonify({"status": "no_food"})

@app.route("/meals", methods=["GET"])
def get_meals():
    return jsonify(meals)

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
            {
                "name": m["data"].get("dish_name"),
                "water_ml": m["data"].get("water_ml", 0),
                "calories": m["data"].get("calories", 0)
            }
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
