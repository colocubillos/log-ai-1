from flask import Flask, request, jsonify, send_file
import openai
import base64
import json
from datetime import datetime

app = Flask(__name__)
client = openai.OpenAI(api_key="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")

meals = []

@app.route('/upload', methods=['POST'])
def upload_photo():
    if 'photo' not in request.files:
        return jsonify({"error": "No photo"}), 400
    
    photo = request.files['photo']
    image_data = base64.b64encode(photo.read()).decode('utf-8')
    
    print("Photo received — analyzing with GPT-4o...")
    
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "You are a nutrition expert. Analyze this photo. If there is food visible, respond ONLY with a JSON object like this: {\"food_detected\": true, \"dish_name\": \"name\", \"calories\": 450, \"protein_g\": 35, \"carbs_g\": 20, \"fats_g\": 28, \"fiber_g\": 5, \"sugar_g\": 4, \"sodium_mg\": 890, \"portion_size\": \"medium\", \"confidence_percent\": 85}. If no food is visible respond ONLY with: {\"food_detected\": false}"
                },
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{image_data}",
                        "detail": "low"
                    }
                }
            ]
        }],
        max_tokens=500
    )
    
    content = response.choices[0].message.content
    print("GPT response:", content)
    
    try:
        result = json.loads(content)
    except:
        result = {"food_detected": False}
    
    if result.get("food_detected"):
        meal = {
            "timestamp": datetime.now().isoformat(),
            "data": result
        }
        meals.append(meal)
        print(f"Food detected: {result['dish_name']} — {result['calories']} cal")
        return jsonify({"status": "saved", "meal": meal})
    else:
        print("No food detected")
        return jsonify({"status": "no_food"})

@app.route('/meals', methods=['GET'])
def get_meals():
    return jsonify(meals)

@app.route('/today', methods=['GET'])
def get_today():
    today = datetime.now().date().isoformat()
    today_meals = [m for m in meals if m['timestamp'].startswith(today)]
    
    total_calories = sum(m['data'].get('calories', 0) for m in today_meals)
    total_protein = sum(m['data'].get('protein_g', 0) for m in today_meals)
    total_carbs = sum(m['data'].get('carbs_g', 0) for m in today_meals)
    total_fats = sum(m['data'].get('fats_g', 0) for m in today_meals)
    
    return jsonify({
        "date": today,
        "total_calories": total_calories,
        "total_protein_g": total_protein,
        "total_carbs_g": total_carbs,
        "total_fats_g": total_fats,
        "meals": today_meals
    })
@app.route('/dashboard')
def dashboard():
    return send_file('dashboard.html')
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080, debug=True)
