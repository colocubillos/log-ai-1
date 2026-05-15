from flask import Flask, request, jsonify, send_file
import openai
import base64
import json
Import os
from datetime import datetime, timedelta

app = Flask(__name__)
client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
C7brBEQE1VrC8zOCz5wmasuJW3PQ69MwZGHUcxpgbWsbFgbqw6neUnsSlSNzgEdQvkB2MzocRxT3BlbkFJQ5ITWRsinF4y7IW88sIaJ0TV_neYjd5LGjlaiez5W2xR5w5h5_IUhQus3cYQ6ujB7-KT8fQJgA")

meals = []
last_detection = {}

MULTI_PORTION_FOODS = ["pizza","donut","burger","sandwich","taco","sushi","dumpling","wing","nugget","cookie","brownie","muffin","cupcake","slice","roll","pancake","waffle"]

def is_multi_portion(dish_name):
    return any(food in dish_name.lower() for food in MULTI_PORTION_FOODS)

def is_duplicate(dish_name):
    if dish_name not in last_detection:
        return False
    diff = datetime.now() - last_detection[dish_name]
    return diff < timedelta(minutes=3 if is_multi_portion(dish_name) else 30)

@app.route("/")
def dashboard():
    return send_file("dashboard.html")

@app.route("/capture", methods=["POST"])
def request_capture():
    global capture_requested
    capture_requested = True
    return jsonify({"status": "capture requested"})

capture_requested = False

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
    image_data = base64.b64encode(photo.read()).decode("utf-8")
    print("Photo received - analyzing...")

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "You are a nutrition AI. Analyze this image for food. Treat food on screens or in photos as real food. Respond ONLY with valid JSON, no other text. If food is visible: Respond with JSON only. If food: {food_detected: true, dish_name: name, calories: number, protein_g: number, carbs_g: number, fats_g: number, fiber_g: number, sugar_g: number, sodium_mg: number, portion_size: description, confidence_percent: number}. If no food: {food_detected: false}"
                },
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_data}", "detail": "high"}
                }
            ]
        }],
        max_tokens=300
    )

    content = response.choices[0].message.content.strip()
    print("GPT:", content)

    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()

    try:
        result = json.loads(content)
    except:
        result = {"food_detected": False}

    if result.get("food_detected"):
        dish = result.get("dish_name", "unknown")
        if is_duplicate(dish):
            print(f"Duplicate: {dish} - skipping")
            return jsonify({"status": "duplicate"})
        last_detection[dish] = datetime.now()
        meal = {"timestamp": datetime.now().isoformat(), "data": result}
        meals.append(meal)
        print(f"Logged: {dish} - {result.get('calories')} cal")
        return jsonify({"status": "saved", "meal": meal})
    else:
        print("No food detected")
        return jsonify({"status": "no_food"})

@app.route("/meals", methods=["GET"])
def get_meals():
    return jsonify(meals)

@app.route("/today", methods=["GET"])
def get_today():
    today = datetime.now().date().isoformat()
    today_meals = [m for m in meals if m["timestamp"].startswith(today)]
    return jsonify({
        "date": today,
        "total_calories": sum(m["data"].get("calories", 0) for m in today_meals),
        "total_protein_g": sum(m["data"].get("protein_g", 0) for m in today_meals),
        "total_carbs_g": sum(m["data"].get("carbs_g", 0) for m in today_meals),
        "total_fats_g": sum(m["data"].get("fats_g", 0) for m in today_meals),
        "meals": today_meals
    })

if __name__ == "@app.route('/dashboard')
def dashboard():
    return send_file('dashboard.html')__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
