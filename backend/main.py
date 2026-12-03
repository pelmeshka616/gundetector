import asyncio
import json
import math
import shutil
import time
from pathlib import Path
from typing import Optional

import paho.mqtt.client as mqtt
import requests
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.database import (
    init_db,
    create_incident,
    update_incident_status,
    get_all_incidents,
    add_emergency_log,
    get_emergency_logs,
)

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOADS_DIR = BASE_DIR / "uploads"
VIDEOS_DIR = UPLOADS_DIR / "videos"
FRONTEND_FILE = BASE_DIR / "frontend" / "index.html"

UPLOADS_DIR.mkdir(exist_ok=True)
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_TOPIC_ALERTS = "weapon_sys/edge/alerts"
MQTT_TOPIC_CONFIG = "weapon_sys/edge/config"
EDGE_HTTP_URL = "http://localhost:8001"
VERIFY_TIMEOUT_SEC = 10

app = FastAPI(title="Smart Weapon Detection Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "frontend")), name="frontend")

# Глобальное состояние
ws_clients: set[WebSocket] = set()
active_alert: Optional[dict] = None
active_timer_task: Optional[asyncio.Task] = None
verification_deadline: float = 0.0
main_loop: Optional[asyncio.AbstractEventLoop] = None
mqtt_client: Optional[mqtt.Client] = None
mqtt_connected = False


async def broadcast(event: dict):
    dead = []
    for ws in list(ws_clients):
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        ws_clients.discard(ws)


async def trigger_emergency_protocol(incident: dict, reason: str):
    """Заглушка экстренного протокола: 112/МВД, планшеты ГБР и мессенджер."""
    status = "CONFIRMED" if reason == "manual" else "AUTO_CONFIRMED"
    update_incident_status(incident["id"], status)
    incident["status"] = status

    # 1. Цифровой пакет на пульт 112 / МВД
    mvd_payload = {
        "protocol": "АПК Безопасный город / Криптошлюз (Эмуляция)",
        "incident_id": incident["id"],
        "threat_class": incident["weapon_class"],
        "confidence": f"{int(incident['confidence'] * 100)}%",
        "location": incident["location"],
        "coordinates": "55.7897° N, 37.5944° E",
        "trigger": "Подтверждено оператором" if reason == "manual" else "Авто-эскалация (истёк таймер 10 сек)",
        "status": "ПЕРЕДАНО НА ПУЛЬТ 112 / МВД",
    }
    log_mvd = add_emergency_log(incident["id"], "112 / МВД", mvd_payload)

    # 2. Пакет на планшеты ГБР
    gbr_payload = {
        "unit": "Экипаж ГБР-04 (Ближайший)",
        "action": "Служба быстрого реагирования вызвана на объект",
        "location": incident["location"],
        "snapshot": incident["image_path"],
        "eta": "3-4 мин",
    }
    log_gbr = add_emergency_log(incident["id"], "Планшеты ГБР", gbr_payload)

    # 3. Заглушка мессенджера (Max)
    msg_payload = {
        "service": "Служебный канал (Max Bot API — Заглушка)",
        "text": f"🚨 ТРЕВОГА! Обнаружено оружие ({incident['weapon_class']}) — {incident['location']}. Статус: {status}",
        "photo": incident["image_path"],
    }
    log_msg = add_emergency_log(incident["id"], "Мессенджер", msg_payload)

    await broadcast({
        "type": "EMERGENCY_DISPATCHED",
        "incident": incident,
        "logs": [log_mvd, log_gbr, log_msg],
    })


async def verification_countdown(incident: dict):
    global active_alert
    try:
        for sec in range(VERIFY_TIMEOUT_SEC, 0, -1):
            await broadcast({
                "type": "TIMER_TICK",
                "incident_id": incident["id"],
                "seconds_left": sec,
            })
            await asyncio.sleep(1)

        # Время вышло -> автоматическая эскалация
        if active_alert and active_alert["id"] == incident["id"]:
            active_alert = None
            await trigger_emergency_protocol(incident, reason="timeout")
    except asyncio.CancelledError:
        pass


async def handle_incoming_alert(data: dict):
    global active_alert, active_timer_task, verification_deadline

    # Если сейчас уже висит неподтверждённая тревога, не перебиваем таймер
    if active_alert is not None:
        return

    incident = create_incident(
        camera_id=data.get("camera_id", "CAM-01"),
        weapon_class=data.get("weapon_class", "weapon"),
        confidence=float(data.get("confidence", 0.0)),
        image_path=data.get("image_path", ""),
        location=data.get("location", "Главный вход (Корпус А)"),
    )
    active_alert = incident
    verification_deadline = time.monotonic() + VERIFY_TIMEOUT_SEC

    # Сразу шлём первичное пуш-уведомление в лог мессенджера (как на диаграмме)
    push_log = add_emergency_log(incident["id"], "Мессенджер (Push)", {
        "text": f"⚠️ Внимание! Подозрение на оружие ({incident['weapon_class']}). Ожидание верификации оператором (10 сек).",
        "camera": incident["camera_id"],
    })

    await broadcast({
        "type": "NEW_ALERT",
        "incident": incident,
        "timeout": VERIFY_TIMEOUT_SEC,
        "push_log": push_log,
    })

    active_timer_task = asyncio.create_task(verification_countdown(incident))


def setup_mqtt():
    global mqtt_client, mqtt_connected

    def on_connect(client, userdata, flags, reason_code, properties):
        global mqtt_connected
        if reason_code == 0:
            mqtt_connected = True
            client.subscribe(MQTT_TOPIC_ALERTS)
            print(f"[Backend] Подключено к MQTT брокеру {MQTT_BROKER}:{MQTT_PORT}")

    def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
        global mqtt_connected
        mqtt_connected = False

    def on_message(client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
            if main_loop:
                asyncio.run_coroutine_threadsafe(handle_incoming_alert(payload), main_loop)
        except Exception as e:
            print(f"[Backend] Ошибка разбора MQTT-пакета: {e}")

    mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="weapon_backend")
    mqtt_client.on_connect = on_connect
    mqtt_client.on_disconnect = on_disconnect
    mqtt_client.on_message = on_message
    try:
        mqtt_client.connect_async(MQTT_BROKER, MQTT_PORT, 60)
        mqtt_client.loop_start()
    except Exception as e:
        print(f"[Backend] Mosquitto недоступен ({e}), работаем через HTTP-фоллбэк.")


@app.on_event("startup")
async def on_startup():
    global main_loop
    init_db()
    main_loop = asyncio.get_running_loop()
    setup_mqtt()


@app.on_event("shutdown")
async def on_shutdown():
    if mqtt_client:
        mqtt_client.loop_stop()


@app.get("/")
async def index():
    return FileResponse(FRONTEND_FILE)


@app.get("/api/state")
async def get_state():
    return {
        "active_alert": active_alert,
        "seconds_left": max(0, math.ceil(verification_deadline - time.monotonic())) if active_alert else None,
        "incidents": get_all_incidents(),
        "emergency_logs": get_emergency_logs(),
        "mqtt_connected": mqtt_connected,
    }


@app.post("/api/edge/alert")
async def receive_edge_alert_http(payload: dict):
    """HTTP-фоллбэк, если Mosquitto не запущен."""
    await handle_incoming_alert(payload)
    return {"status": "ok"}


@app.post("/api/incidents/{incident_id}/confirm")
async def confirm_incident(incident_id: int):
    global active_alert, active_timer_task
    if not active_alert or active_alert["id"] != incident_id:
        raise HTTPException(status_code=409, detail="Тревога уже обработана")
    if active_timer_task:
        active_timer_task.cancel()
        active_timer_task = None
    target = active_alert if (active_alert and active_alert["id"] == incident_id) else None
    active_alert = None
    if target:
        await trigger_emergency_protocol(target, reason="manual")
    return {"status": "confirmed"}


@app.post("/api/incidents/{incident_id}/dismiss")
async def dismiss_incident(incident_id: int):
    global active_alert, active_timer_task
    if not active_alert or active_alert["id"] != incident_id:
        raise HTTPException(status_code=409, detail="Тревога уже обработана")
    if active_timer_task:
        active_timer_task.cancel()
        active_timer_task = None
    active_alert = None
    update_incident_status(incident_id, "FALSE_POSITIVE")
    await broadcast({
        "type": "ALERT_DISMISSED",
        "incident_id": incident_id,
    })
    return {"status": "false_positive"}


class EdgeConfig(BaseModel):
    confidence: Optional[float] = None
    guard_zone: Optional[list[list[float]]] = None
    use_guard_zone: Optional[bool] = None
    use_uniform_filter: Optional[bool] = None
    demo_mode: Optional[bool] = None
    source: Optional[str] = None


def push_config_to_edge(cfg: dict):
    queued = False
    if mqtt_client and mqtt_connected:
        queued = mqtt_client.publish(MQTT_TOPIC_CONFIG, json.dumps(cfg)).rc == mqtt.MQTT_ERR_SUCCESS
    try:
        response = requests.post(f"{EDGE_HTTP_URL}/config", json=cfg, timeout=1.5)
        response.raise_for_status()
        return {"status": "applied", "state": response.json().get("state")}
    except (requests.RequestException, ValueError):
        if queued:
            return {"status": "queued"}
        raise HTTPException(status_code=503, detail="Edge-узел недоступен. Проверьте его подключение.")


@app.get("/api/edge/status")
async def get_edge_status():
    def fetch_status():
        try:
            response = requests.get(f"{EDGE_HTTP_URL}/status", timeout=1.5)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError):
            raise HTTPException(status_code=503, detail="Edge-узел недоступен")

    return await asyncio.to_thread(fetch_status)


@app.get("/api/edge/video_feed")
async def get_video_feed():
    # Same-origin proxy: the operator's browser need not reach localhost:8001.
    def open_stream():
        try:
            response = requests.get(f"{EDGE_HTTP_URL}/video_feed", stream=True, timeout=(2, 10))
            response.raise_for_status()
            return response
        except requests.RequestException:
            raise HTTPException(status_code=503, detail="Видеопоток недоступен")

    response = await asyncio.to_thread(open_stream)

    def frames():
        try:
            yield from response.iter_content(chunk_size=4096)
        finally:
            response.close()

    return StreamingResponse(frames(), media_type=response.headers.get(
        "content-type", "multipart/x-mixed-replace; boundary=frame"),
        headers={"Cache-Control": "no-store"})


@app.post("/api/edge/config")
async def update_edge_config(cfg: EdgeConfig):
    data = {k: v for k, v in cfg.model_dump().items() if v is not None}
    result = await asyncio.to_thread(push_config_to_edge, data)
    return {**result, "config": data}


@app.post("/api/upload_video")
async def upload_video(file: UploadFile = File(...)):
    safe_name = Path(file.filename).name
    dest = VIDEOS_DIR / safe_name
    with dest.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    result = await asyncio.to_thread(push_config_to_edge, {"source": str(dest)})
    return {**result, "path": str(dest), "filename": safe_name}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_clients.discard(ws)
