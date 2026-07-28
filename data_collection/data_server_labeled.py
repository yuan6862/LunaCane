from flask import Flask, request, jsonify
import argparse
import csv
import json
import os
import math
import re
import threading
from datetime import datetime

app = Flask(__name__)

# ===============================
# 当前采集动作标签
# 推荐通过命令行指定，例如:
# python data_collection/data_server_labeled.py --label fall --participant p01
# 可选示例：stand / walk / sit_down / put_down / tap / fall
# ===============================
CURRENT_LABEL = "walk"
SESSION_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
PARTICIPANT = "unknown"
MOUNT_POSITION = "unknown"
NOTE = ""
STANDARD_LABELS = ("stand", "walk", "sit_down", "put_down", "tap", "fall")
LABEL_ALIASES = {
    "sitdown": "sit_down",
    "sit-down": "sit_down",
    "putdown": "put_down",
    "put-down": "put_down",
}

# CSV 统一存放到项目 data/raw/ 目录，供 ml/preprocess.py 直接读取
_RAW_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
CSV_FILE = os.path.join(_RAW_DIR, f"bmi_data_{CURRENT_LABEL}_{SESSION_ID}.csv")
META_FILE = os.path.join(_RAW_DIR, f"bmi_data_{CURRENT_LABEL}_{SESSION_ID}.json")

HEADER = [
    "pc_time",
    "esp_time_ms",
    "ax", "ay", "az",
    "gx", "gy", "gz",
    "acc_mag",
    "gyro_mag",
    "label",
    "session_id",
    "participant",
    "mount_position",
    "note",
    "device_id", "batch_seq", "hardware_rev", "firmware_version",
    "imu_orientation", "axis_map", "sample_rate_hz",
    "accel_range_g", "gyro_range_dps", "imu_address",
]

REQUIRED_SAMPLE_FIELDS = ("t", "ax", "ay", "az", "gx", "gy", "gz")
_seen_batches = set()
_batch_lock = threading.Lock()


def sanitize_label(value):
    """Keep labels filename-safe and consistent for training."""
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]+", "_", value.strip().lower())
    cleaned = cleaned.strip("_") or "unknown"
    return LABEL_ALIASES.get(cleaned, cleaned)


def configure_session(label, participant, mount_position, note, output_dir):
    global CURRENT_LABEL, SESSION_ID, PARTICIPANT, MOUNT_POSITION, NOTE, CSV_FILE, META_FILE, _RAW_DIR

    CURRENT_LABEL = sanitize_label(label)
    PARTICIPANT = participant.strip() or "unknown"
    MOUNT_POSITION = mount_position.strip() or "unknown"
    NOTE = note.strip()
    _RAW_DIR = output_dir
    SESSION_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
    CSV_FILE = os.path.join(_RAW_DIR, f"bmi_data_{CURRENT_LABEL}_{SESSION_ID}.csv")
    META_FILE = os.path.join(_RAW_DIR, f"bmi_data_{CURRENT_LABEL}_{SESSION_ID}.json")


def init_csv():
    """创建本次采集 CSV 和配套元数据文件。"""
    os.makedirs(_RAW_DIR, exist_ok=True)
    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(HEADER)
    metadata = {
        "session_id": SESSION_ID,
        "label": CURRENT_LABEL,
        "participant": PARTICIPANT,
        "mount_position": MOUNT_POSITION,
        "note": NOTE,
        "standard_labels": STANDARD_LABELS,
        "csv_columns": HEADER,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    with open(META_FILE, "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)


def finite_float(value, field):
    """Convert a required numeric field, rejecting missing/NaN/infinite values."""
    try:
        converted = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number") from None
    if not math.isfinite(converted):
        raise ValueError(f"{field} must be finite")
    return converted


def validate_sample(sample, index):
    if not isinstance(sample, dict):
        raise ValueError(f"samples[{index}] must be an object")
    missing = [field for field in REQUIRED_SAMPLE_FIELDS if field not in sample]
    if missing:
        raise ValueError(f"samples[{index}] missing fields: {', '.join(missing)}")
    parsed = {field: finite_float(sample[field], f"samples[{index}].{field}") for field in REQUIRED_SAMPLE_FIELDS}
    if parsed["t"] < 0 or not parsed["t"].is_integer():
        raise ValueError(f"samples[{index}].t must be a non-negative integer")
    parsed["t"] = int(parsed["t"])
    return parsed


@app.route("/", methods=["GET"])
def index():
    """用于浏览器检查服务器是否正常运行。"""
    return jsonify({
        "status": "running",
        "current_label": CURRENT_LABEL,
        "session_id": SESSION_ID,
        "participant": PARTICIPANT,
        "mount_position": MOUNT_POSITION,
        "standard_labels": STANDARD_LABELS,
        "csv_file": CSV_FILE,
        "message": "Flask server is ready to receive ESP32 BMI270 data."
    })


@app.route("/sensor", methods=["POST"])
def sensor():
    """接收 ESP32 发送来的 samples 数据，并保存到 CSV。"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "body must be a JSON object"}), 400
    samples = data.get("samples", [])

    if not isinstance(samples, list):
        return jsonify({
            "status": "error",
            "message": "samples must be a list"
        }), 400

    if not samples:
        return jsonify({"status": "error", "message": "samples must not be empty"}), 400

    try:
        valid_samples = [validate_sample(sample, index) for index, sample in enumerate(samples)]
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    batch_fields = ("device_id", "session_id", "batch_seq")
    present_batch_fields = [field for field in batch_fields if field in data]
    if present_batch_fields and len(present_batch_fields) != len(batch_fields):
        return jsonify({"status": "error", "message": "device_id, session_id and batch_seq must be supplied together"}), 400

    batch_key = None
    if len(present_batch_fields) == len(batch_fields):
        if not isinstance(data["batch_seq"], int) or data["batch_seq"] < 0:
            return jsonify({"status": "error", "message": "batch_seq must be a non-negative integer"}), 400
        batch_key = (str(data["device_id"]), str(data["session_id"]), data["batch_seq"])
        with _batch_lock:
            if batch_key in _seen_batches:
                return jsonify({"status": "ok", "duplicate": True, "received": len(valid_samples)}), 200
            # Reserve before writing so concurrent retries cannot both reach CSV.
            _seen_batches.add(batch_key)

    try:
        with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)

            for s in valid_samples:
                ax, ay, az = s["ax"], s["ay"], s["az"]
                gx, gy, gz = s["gx"], s["gy"], s["gz"]

                # 合加速度与合角速度，后面做机器学习特征时很有用
                acc_mag = math.sqrt(ax * ax + ay * ay + az * az)
                gyro_mag = math.sqrt(gx * gx + gy * gy + gz * gz)

                writer.writerow([
                    datetime.now().isoformat(timespec="milliseconds"), s["t"],
                    ax, ay, az, gx, gy, gz, acc_mag, gyro_mag,
                    CURRENT_LABEL, SESSION_ID, PARTICIPANT, MOUNT_POSITION, NOTE,
                    data.get("device_id", "legacy"), data.get("batch_seq", ""),
                    data.get("hardware_rev", "unknown"), data.get("firmware_version", "unknown"),
                    data.get("imu_orientation", "unknown"), data.get("axis_map", "unknown"),
                    data.get("sample_rate_hz", ""), data.get("accel_range_g", ""),
                    data.get("gyro_range_dps", ""), data.get("imu_address", ""),
                ])
    except OSError:
        if batch_key is not None:
            with _batch_lock:
                _seen_batches.discard(batch_key)
        raise

    return jsonify({
        "status": "ok",
        "label": CURRENT_LABEL,
        "csv_file": CSV_FILE,
        "received": len(valid_samples),
        "duplicate": False,
    })


def parse_args():
    parser = argparse.ArgumentParser(description="Collect labeled BMI270 data from ESP32.")
    parser.add_argument(
        "--label",
        default=os.getenv("LUNACANE_LABEL", CURRENT_LABEL),
        help=f"Action label, recommended: {', '.join(STANDARD_LABELS)}.",
    )
    parser.add_argument("--participant", default=os.getenv("LUNACANE_PARTICIPANT", "unknown"), help="Collector/person id.")
    parser.add_argument("--mount-position", default=os.getenv("LUNACANE_MOUNT_POSITION", "cane_body"), help="IMU mounting position.")
    parser.add_argument("--note", default=os.getenv("LUNACANE_NOTE", ""), help="Short note for this session.")
    parser.add_argument("--output-dir", default=_RAW_DIR, help="Directory for CSV and metadata output.")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    configure_session(args.label, args.participant, args.mount_position, args.note, args.output_dir)
    init_csv()
    print(f"采集标签: {CURRENT_LABEL}")
    if CURRENT_LABEL not in STANDARD_LABELS:
        print(f"警告: {CURRENT_LABEL} 不是推荐标准标签，训练时会被归为非跌倒普通动作。")
    print(f"采集文件: {CSV_FILE}")
    print(f"元数据文件: {META_FILE}")

    # host="0.0.0.0" 表示允许局域网内 ESP32 访问电脑服务器
    # ESP32 代码里的 serverUrl 仍然要写电脑当前的局域网 IP，例如：
    # http://192.168.1.100:8000/sensor
    app.run(host="0.0.0.0", port=8000, debug=False, use_reloader=False)
