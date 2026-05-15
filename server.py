from flask import Flask, request, jsonify, send_file
import openai
import base64
import json
import os
import psycopg2
from datetime import datetime

app = Flask(__name__)
client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

def get_db():
    return psycopg2.connect(os.environ.get("DATABASE_URL"))

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('''CREATE TABLE IF NOT EXISTS meals (
        id SERIAL PRIMARY KEY,
        timestamp TEXT,
        data JSONB
    )''')
    conn.commit()
    cur.close()
    conn.close()

init_db()

@app.route('/upload', methods=['POST'])
def upload_photo():
    if 'photo' not in request.files:
        return jsonify({"error": "No photo"}), 400

    photo = request.files['photo']
    image_data = base64.b64encode(photo.read()).decode('utf-8')

    print("Photo received - analyzing with GPT-4o...")

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": "You are a nutrition expert. Analyze this photo. If there is food visible, respond ONLY with a JSON object like: {\"food_detected\": true, \"dish_name\": \"name\", \"calories\": 000, \"protein_g\": 00, \"carbs_g\": 00, \"fats_g\": 00}. If no food, respond ONLY with: {\"food_detected\": false}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
            ]
        }],
        max_tokens=300
    )

    raw = response.choices[0].message.content.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    result = json.loads(raw.strip())
    print(f"GPT response: {result}")

    if result.get("food_detected"):
        print(f"Food detected: {result.get('dish_name')} - {result.get('calories')} cal")
        conn = get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO meals (timestamp, data) VALUES (%s, %s)",
                    (datetime.now().isoformat(), json.dumps(result)))
        conn.commit()
        cur.close()
        conn.close()
        return jsonify(result)
    else:
        print("No food detected")
        return jsonify(result)

@app.route('/meals', methods=['GET'])
def get_meals():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT timestamp, data FROM meals")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return jsonify([{"timestamp": r[0], "data": r[1]} for r in rows])

@app.route('/today', methods=['GET'])
def get_today():
    today = datetime.now().date().isoformat()
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT timestamp, data FROM meals WHERE timestamp LIKE %s", (today + '%',))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    today_meals = [{"timestamp": r[0], "data": r[1]} for r in rows]
    return jsonify({
        "date": today,
        "total_calories": sum(m["data"].get("calories", 0) for m in today_meals),
        "total_protein_g": sum(m["data"].get("protein_g", 0) for m in today_meals),
        "total_carbs_g": sum(m["data"].get("carbs_g", 0) for m in today_meals),
        "total_fats_g": sum(m["data"].get("fats_g", 0) for m in today_meals),
        "meals": today_meals
    })

@app.route('/dashboard')
def dashboard():
    return send_file('dashboard.html')

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
