from flask import Flask, request, jsonify
import csv
import os
from datetime import datetime
import math

app = Flask(__name__)

# 调试用（无标签），CSV 存到 data/raw/ 与训练代码保持一致
_RAW_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
os.makedirs(_RAW_DIR, exist_ok=True)
CSV_FILE = os.path.join(_RAW_DIR, "bmi_data_debug.csv")
MAX_SAMPLES = int(os.getenv("LUNACANE_DEBUG_MAX_SAMPLES", "3000"))
sample_count = 0

# 如果文件不存在，先写表头
if not os.path.exists(CSV_FILE):
    with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "pc_time",
            "esp_time_ms",
            "ax", "ay", "az",
            "gx", "gy", "gz"
        ])

@app.route("/sensor", methods=["POST"])
def sensor():
    global sample_count
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "body must be a JSON object"}), 400
    samples = data.get("samples", [])
    if not isinstance(samples, list) or not samples:
        return jsonify({"status": "error", "message": "samples must be a non-empty list"}), 400

    fields = ("t", "ax", "ay", "az", "gx", "gy", "gz")
    validated = []
    for index, sample in enumerate(samples):
        try:
            row = [float(sample[field]) for field in fields]
        except (KeyError, TypeError, ValueError):
            return jsonify({"status": "error", "message": f"invalid numeric field in samples[{index}]"}), 400
        if not all(math.isfinite(value) for value in row):
            return jsonify({"status": "error", "message": f"non-finite value in samples[{index}]"}), 400
        validated.append(row)

    if sample_count >= MAX_SAMPLES:
        return jsonify({"status": "full", "received": 0, "max_samples": MAX_SAMPLES})

    with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)

        writable_samples = validated[:max(0, MAX_SAMPLES - sample_count)]
        for s in writable_samples:
            writer.writerow([
                datetime.now().isoformat(),
                *s,
            ])
        sample_count += len(writable_samples)

    return jsonify({"status": "ok", "received": len(writable_samples), "total": sample_count})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False, use_reloader=False)
