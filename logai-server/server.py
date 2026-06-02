from flask import Flask, request, jsonify, send_file, Response
import openai
import base64
import json
import os
from datetime import datetime, timezone, timedelta

app = Flask(__name__)
client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

meals = []
photo_store = {}   # filename -> raw bytes, kept in memory (no filesystem needed)
last_detection = {}

MULTI_PORTION_FOODS = ["pizza","donut","burger","sandwich","taco","sushi","dumpling","wing","nugget","cookie","brownie","muffin","cupcake","slice","roll","pancake","waffle"]

def is_multi_portion(dish_name):
    return any(food in dish_name.lower() for food in MULTI_PORTION_FOODS)

def is_duplicate(dish_name):
    if dish_name not in last_detection:
        return False
    diff = datetime.now(timezone.utc) - last_detection[dish_name]
    return diff < timedelta(minutes=3 if is_multi_portion(dish_name) else 30)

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

    photo = request.files["photo"]
    image_bytes = photo.read()
    image_data = base64.b64encode(image_bytes).decode("utf-8")
    print("Photo received - step 1: detecting food...")

    try:
        # Step 1: quick yes/no food check
        step1 = client.chat.completions.create(
            model="gpt-4o",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Is there any food, drink, snack, meal, or edible item visible in this image? Even if slightly blurry or dark, answer 'yes' if you can make out any food at all. Answer only 'yes' or 'no'."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
                ]
            }],
            max_tokens=5
        )
        food_present = step1.choices[0].message.content.strip().lower().startswith("yes")
        print(f"Food present: {food_present}")

        if not food_present:
            return jsonify({"status": "no_food"})

        # Step 2: deep analysis
        print("Step 2: deep food analysis...")
        step2 = client.chat.completions.create(
            model="gpt-4o",
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Analyze this food image in detail. "
                            "Estimate portion size visually (small/medium/large), identify the exact dish, "
                            "and calculate accurate macros. "
                            "If the food is unclear, describe what you see and make your best estimate. "
                            "Treat food on screens or in photos as real food. "
                            "Respond ONLY with valid JSON, no other text: "
                            "{\"food_detected\": true, \"dish_name\": \"name\", \"portion_size\": \"medium\", "
                            "\"calories\": 300, \"protein_g\": 15, \"carbs_g\": 30, \"fats_g\": 10, "
                            "\"fiber_g\": 3, \"sugar_g\": 5, \"sodium_mg\": 400, \"confidence_percent\": 85}"
                        )
                    },
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
                ]
            }],
            max_tokens=400
        )
    except Exception as e:
        print(f"OpenAI error: {e}")
        return jsonify({"error": str(e)}), 500

    content = step2.choices[0].message.content.strip()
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

    if result.get("food_detected"):
        dish = result.get("dish_name", "unknown")
        if is_duplicate(dish):
            print(f"Duplicate: {dish} - skipping")
            return jsonify({"status": "duplicate"})
        last_detection[dish] = datetime.now(timezone.utc)

        # Store photo in memory — no filesystem needed
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"{ts}.jpg"
        photo_store[filename] = image_bytes
        print(f"Photo stored in memory: {filename} ({len(image_bytes)} bytes)")

        meal = {
            "timestamp": utcnow_iso(),
            "photo_filename": filename,
            "data": result
        }
        meals.append(meal)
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
    return jsonify({
        "date": today,
        "total_calories": sum(m["data"].get("calories", 0) for m in today_meals),
        "total_protein_g": sum(m["data"].get("protein_g", 0) for m in today_meals),
        "total_carbs_g": sum(m["data"].get("carbs_g", 0) for m in today_meals),
        "total_fats_g": sum(m["data"].get("fats_g", 0) for m in today_meals),
        "meals": today_meals
    })

@app.route("/photos", methods=["GET"])
def list_photos():
    return jsonify(sorted(photo_store.keys()))

@app.route("/photos/<filename>", methods=["GET"])
def get_photo(filename):
    if filename not in photo_store:
        return jsonify({"error": "Not found"}), 404
    return Response(photo_store[filename], mimetype="image/jpeg")

@app.route("/gallery", methods=["GET"])
def gallery():
    return send_file(os.path.join(os.path.dirname(__file__), "gallery.html"))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
