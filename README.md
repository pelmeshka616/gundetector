🛡️ AegisEdge — Умная система детекции оружия (YOLOv8)

Проект создан для распознавания вооружённых людей в общественных местах и находится в стадии разработки.

Децентрализованный программный комплекс превентивного обнаружения холодного и огнестрельного оружия в реальном времени на базе YOLOv8, FastAPI, MQTT (Mosquitto) и модуля контекстной фильтрации ложных срабатываний.

🏗️ Архитектура системы

Система построена по трёхуровневой модели:

Edge-узел (edge/)

Захват видеопотока с веб-камеры или загруженного .mp4 файла.

Детекция 9 классов оружия (Automatic Rifle, Handgun, Knife, Shotgun, SMG, Sniper, Sword, Bazooka, Grenade Launcher) с помощью дообученной модели best.pt.

Вспомогательная модель yolov8n.pt для обнаружения людей (фильтр униформы) и демо-режима.

Автоматический выбор ускорителя: CUDA (NVIDIA GPU), MPS (Apple Silicon) или CPU.

Контекстный фильтр (edge/context_filter.py):

Зона охраны — подавление тревоги, если оружие находится внутри заданного полигона.

Униформа — HSV-анализ области торса человека на наличие цветов служебной формы (тёмно-синяя форма, олива, сигнальный жилет).

Отправка легковесных JSON мета-пакетов с тревогами в брокер MQTT (с автоматическим HTTP-фоллбэком).

Backend (backend/)

FastAPI + WebSockets для мгновенной доставки алертов на пульт оператора.

Подписка на топики Mosquitto (weapon_sys/edge/alerts, weapon_sys/edge/config).

SQLite (incidents.db) для хранения архива инцидентов и журнала экстренных вызовов.

Таймер верификации угрозы (10 секунд): подтверждение оператором, отмена (False Positive) или автоматическая эскалация по истечении времени.

Локальная эмуляция шлюзов оповещения (112 / МВД, планшеты ГБР, служебный мессенджер).

Frontend (frontend/index.html)

Веб-панель оператора (HTML + Tailwind CSS + Vanilla JS).

Лайв-трансляция с камеры, переключение источников (веб-камера / .mp4), настройка порога Confidence и фильтров.

Интерактивное рисование полигона зоны охраны по точкам прямо поверх видео.

Визуальная тревога с обратным отсчётом, архив инцидентов и вкладка логов 112 / ГБР.

📁 Структура проекта

gundetector/
├── backend/
│   ├── database.py          # Работа с SQLite (инциденты и логи 112/ГБР)
│   └── main.py              # FastAPI сервер, WebSockets, MQTT-подписчик
├── edge/
│   ├── context_filter.py    # Фильтры зоны охраны (полигон) и униформы (HSV)
│   └── edge_node.py         # Инференс YOLOv8, MJPEG-стрим, отправка алертов
├── frontend/
│   └── index.html           # Веб-панель пульта охраны
├── runs_weapon/
│   └── yolov8_weapons/
│       └── weights/
│           └── best.pt      # Обученные веса модели детекции оружия
├── train.py                 # Скрипт скачивания датасета с Kaggle и обучения YOLOv8
├── requirements.txt         # Зависимости Python
└── .gitignore


⚙️ Установка

Windows (NVIDIA GPU / CUDA)

python -m venv venv
venv\Scripts\activate
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements.txt


Установка MQTT-брокера Mosquitto (опционально, без него работает HTTP-фоллбэк):

winget install EclipseFoundation.Mosquitto


macOS (Apple Silicon / MPS)

python3 -m venv venv
source venv/bin/activate
pip install torch torchvision
pip install -r requirements.txt


Установка и запуск Mosquitto:

brew install mosquitto
brew services start mosquitto


🧠 Обучение модели (опционально)

Если нужно заново обучить веса best.pt на датасете snehilsanyal/weapon-detection-test с Kaggle:

pip install kagglehub pyyaml
python train.py


После завершения веса сохранятся в runs_weapon/yolov8_weapons/weights/best.pt, а графики метрик (results.png, confusion_matrix.png) — в папке runs_weapon/yolov8_weapons/.

🚀 Запуск системы

Запускать из корня проекта в двух разных терминалах (с активированным venv):

Терминал 1 — Backend и веб-интерфейс:

uvicorn backend.main:app --host 0.0.0.0 --port 8000


Терминал 2 — Edge-узел с YOLOv8:

python -m edge.edge_node


После запуска откройте в браузере: http://localhost:8000