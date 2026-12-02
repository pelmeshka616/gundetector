import json
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import paho.mqtt.client as mqtt
import requests
import torch
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from ultralytics import YOLO

from edge.context_filter import evaluate_context

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)

MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_TOPIC_ALERTS = "weapon_sys/edge/alerts"
MQTT_TOPIC_CONFIG = "weapon_sys/edge/config"
BACKEND_FALLBACK_URL = "http://localhost:8000/api/edge/alert"

# Автоопределение ускорителя
if torch.cuda.is_available():
    DEVICE = "cuda"
elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
    DEVICE = "mps"
else:
    DEVICE = "cpu"

print(f"[Edge] Выбран ускоритель: {DEVICE.upper()}")

# 1. обученная модель на 9 классов оружия
WEAPON_MODEL_PATH = BASE_DIR / "runs_weapon" / "yolov8_weapons" / "weights" / "best.pt"
if not WEAPON_MODEL_PATH.exists():
    raise FileNotFoundError(
        f"Не найдены веса {WEAPON_MODEL_PATH}! Проверь, что обучение завершилось и файл лежит на месте."
    )

weapon_model = YOLO(str(WEAPON_MODEL_PATH))
print(f"[Edge] Загружена модель оружия: {WEAPON_MODEL_PATH.name} (классы: {list(weapon_model.names.values())})")

# 2. Вспомогательная модель (COCO): класс 0 = person (для фильтра униформы), класс 67 = cell phone (для демо-режима)
aux_model = YOLO("yolov8n.pt")

state = {
    "source": "webcam",
    "source_changed": False,
    "confidence": 0.45,
    "guard_zone": [],
    "use_guard_zone": True,
    "use_uniform_filter": True,
    "demo_mode": True,
    "fps": 0.0,
    "device": DEVICE.upper(),
}

frame_lock = threading.Lock()
latest_jpeg: bytes | None = None
last_alert_time = 0.0
ALERT_COOLDOWN_SEC = 11.0

# MQTT клиент
mqtt_connected = False
mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="weapon_edge_node")


def on_mqtt_connect(client, userdata, flags, reason_code, properties):
    global mqtt_connected
    if reason_code == 0:
        mqtt_connected = True
        client.subscribe(MQTT_TOPIC_CONFIG)
        print(f"[Edge] Подключено к Mosquitto {MQTT_BROKER}:{MQTT_PORT}")


def on_mqtt_message(client, userdata, msg):
    try:
        cfg = json.loads(msg.payload.decode("utf-8"))
        apply_config(cfg)
    except Exception as e:
        print(f"[Edge] Ошибка конфига MQTT: {e}")


mqtt_client.on_connect = on_mqtt_connect
mqtt_client.on_message = on_mqtt_message
try:
    mqtt_client.connect_async(MQTT_BROKER, MQTT_PORT, 60)
    mqtt_client.loop_start()
except Exception as e:
    print(f"[Edge] Mosquitto не найден ({e}), буду слать тревоги напрямую на Backend HTTP.")


def apply_config(cfg: dict):
    for key in ("confidence", "guard_zone", "use_guard_zone", "use_uniform_filter", "demo_mode"):
        if key in cfg:
            state[key] = cfg[key]
    if "source" in cfg and cfg["source"] != state["source"]:
        state["source"] = cfg["source"]
        state["source_changed"] = True

    if "guard_zone" in cfg:
        print(f"[Edge] Зона охраны обновлена: {len(cfg['guard_zone'])} точек")


def send_alert_packet(frame: np.ndarray, weapon_class: str, conf: float):
    global last_alert_time
    now = time.time()
    if now - last_alert_time < ALERT_COOLDOWN_SEC:
        return
    last_alert_time = now

    filename = f"incident_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    save_path = UPLOADS_DIR / filename
    cv2.imwrite(str(save_path), frame)

    payload = {
        "camera_id": "CAM-01 (Edge)",
        "weapon_class": weapon_class,
        "confidence": conf,
        "image_path": f"/uploads/{filename}",
        "location": "Главный вход (Корпус А)",
    }

    if mqtt_connected:
        mqtt_client.publish(MQTT_TOPIC_ALERTS, json.dumps(payload))
        print(f"[Edge -> MQTT] Отправлена тревога: {weapon_class} ({conf:.2f})")
    else:
        try:
            requests.post(BACKEND_FALLBACK_URL, json=payload, timeout=2.0)
            print(f"[Edge -> HTTP] Отправлена тревога: {weapon_class} ({conf:.2f})")
        except Exception as e:
            print(f"[Edge] Не удалось отправить тревогу на Backend: {e}")


def open_capture(source: str):
    if source == "webcam":
        cap = cv2.VideoCapture(0)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        return cap
    return cv2.VideoCapture(source)


def inference_loop():
    global latest_jpeg
    cap = open_capture(state["source"])
    prev_time = time.time()
    streak = 0  # Счётчик подряд идущих кадров с угрозой

    while True:
        if state["source_changed"]:
            state["source_changed"] = False
            if cap is not None:
                cap.release()
            cap = open_capture(state["source"])
            streak = 0

        ret, frame = cap.read() if cap and cap.isOpened() else (False, None)
        if not ret:
            if state["source"] != "webcam" and cap is not None:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            frame = np.zeros((480, 640, 3), dtype=np.uint8)
            cv2.putText(frame, "NO CAMERA SIGNAL - UPLOAD VIDEO", (70, 240),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
            time.sleep(0.1)
        else:
            h, w = frame.shape[:2]
            if w > 960:
                scale = 960 / w
                frame = cv2.resize(frame, (960, int(h * scale)))

            h, w = frame.shape[:2]
            person_boxes = []
            weapon_detections = []

            # 1. Прогон  модели оружия (best.pt)
            w_results = weapon_model(frame, conf=state["confidence"], device=DEVICE, verbose=False)[0]
            for box in w_results.boxes:
                cls_id = int(box.cls[0])
                label = weapon_model.names[cls_id]
                conf = float(box.conf[0])
                x1, y1, x2, y2 = map(int, box.xyxy[0])
                weapon_detections.append((label, conf, (x1, y1, x2, y2)))

            # 2. Прогон вспомогательной модели (люди для униформы + телефон для демо)
            aux_classes = []
            if state["use_uniform_filter"]:
                aux_classes.append(0)   # person
            if state["demo_mode"]:
                aux_classes.append(67)  # cell phone

            if aux_classes:
                a_results = aux_model(
                    frame, conf=state["confidence"], classes=aux_classes, device=DEVICE, verbose=False
                )[0]
                for box in a_results.boxes:
                    cls_id = int(box.cls[0])
                    conf = float(box.conf[0])
                    x1, y1, x2, y2 = map(int, box.xyxy[0])
                    if cls_id == 0:
                        person_boxes.append((x1, y1, x2, y2))
                    elif cls_id == 67:
                        weapon_detections.append(("cell phone", conf, (x1, y1, x2, y2)))

            # Рисуем полигон зоны охраны
            # Рисуем полигон зоны охраны
            if state["use_guard_zone"] and len(state["guard_zone"]) >= 3:
                pts = np.array([[int(p[0] * w), int(p[1] * h)] for p in state["guard_zone"]], dtype=np.int32)
                overlay = frame.copy()
                cv2.fillPoly(overlay, [pts], (0, 180, 0))
                cv2.addWeighted(overlay, 0.22, frame, 0.78, 0, frame)
                cv2.polylines(frame, [pts], True, (0, 255, 0), 2)
                label_pos = (pts[0][0] + 8, max(55, pts[0][1] + 24))
                cv2.putText(frame, "GUARD ZONE", label_pos, cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 2)

            threat_found = None

            for label, conf, wbox in weapon_detections:
                x1, y1, x2, y2 = wbox
                suppressed, reason = evaluate_context(
                    frame=frame,
                    weapon_box=wbox,
                    person_boxes=person_boxes,
                    guard_zone=state["guard_zone"],
                    use_guard_zone=state["use_guard_zone"],
                    use_uniform_filter=state["use_uniform_filter"],
                )

                if suppressed:
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 190, 0), 2)
                    cv2.putText(frame, f"FILTERED: {reason}", (x1, max(20, y1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 190, 0), 2)
                else:
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 3)
                    display_name = "WEAPON (DEMO)" if label == "cell phone" else label.upper()
                    cv2.putText(frame, f"{display_name} {int(conf * 100)}%", (x1, max(20, y1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2)
                    threat_found = (display_name, conf)

            if threat_found:
                streak += 1
                if streak >= 3:
                    send_alert_packet(frame.copy(), threat_found[0], threat_found[1])
                    streak = 0
            else:
                streak = 0

            curr_time = time.time()
            dt = curr_time - prev_time
            prev_time = curr_time
            state["fps"] = round(1.0 / dt, 1) if dt > 0 else 0.0

            cv2.putText(
                frame,
                f"EDGE [{DEVICE.upper()}] | FPS: {state['fps']} | MQTT: {'ON' if mqtt_connected else 'HTTP'}",
                (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 128),
                2,
            )

        ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if ok:
            with frame_lock:
                latest_jpeg = jpg.tobytes()

        if state["source"] != "webcam":
            time.sleep(0.025)


edge_app = FastAPI(title="Edge Node")
edge_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def mjpeg_generator():
    while True:
        with frame_lock:
            frame_bytes = latest_jpeg
        if frame_bytes:
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame_bytes + b"\r\n"
            )
        time.sleep(0.03)


@edge_app.get("/video_feed")
def video_feed():
    return StreamingResponse(mjpeg_generator(), media_type="multipart/x-mixed-replace; boundary=frame")


@edge_app.post("/config")
def update_config_http(cfg: dict):
    apply_config(cfg)
    return {"status": "ok", "state": state}


@edge_app.get("/status")
def edge_status():
    return state


if __name__ == "__main__":
    t = threading.Thread(target=inference_loop, daemon=True)
    t.start()
    uvicorn.run(edge_app, host="0.0.0.0", port=8001)