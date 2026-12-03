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

Веб-панель оператора (HTML + CSS + Vanilla JS), без CDN и отдельной frontend-сборки.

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
│   ├── index.html           # Разметка пульта оператора
│   ├── styles.css           # Адаптивный тёмный интерфейс
│   └── app.js               # API, WebSocket, настройки и полигон
├── runs_weapon/
│   └── yolov8_weapons/
│       └── weights/
│           └── best.pt      # Обученные веса модели детекции оружия
├── train.py                 # Скрипт скачивания датасета с Kaggle и обучения YOLOv8
├── requirements.txt         # Зависимости Python
└── .gitignore


⚙️ Установка

Для закреплённых зависимостей используйте **Python 3.11 или 3.12**. Системный Python 3.14 не подходит для NumPy 1.26.4.

Linux (CPU, без NVIDIA CUDA)

Если Python 3.11 уже установлен:

```bash
python3.11 -m venv .venv
```

Если установлен только более новый Python, создайте окружение через [uv](https://docs.astral.sh/uv/getting-started/installation/), который скачает Python 3.11 автоматически:

```bash
uv venv --python 3.11 --seed .venv
```

Затем установите CPU-сборку PyTorch и остальные зависимости:

```bash
.venv/bin/python -m pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python -m pip install -r requirements.txt
```

Запуск в двух терминалах из корня проекта (активация окружения не обязательна):

```bash
# Терминал 1: Backend и frontend
.venv/bin/python -m uvicorn backend.main:app --port 8000
```

```bash
# Терминал 2: Edge-узел
.venv/bin/python -m edge.edge_node
```

Откройте `http://localhost:8000`. Веб-камера используется на машине, где запущен Edge. Если камеры нет, загрузите видео через пульт. При первом запуске Edge скачивает вспомогательную модель `yolov8n.pt` (нужен интернет).

Для привычных команд `python` и `uvicorn` можно выполнить `source .venv/bin/activate` **в каждом терминале**. Не устанавливайте `uvicorn` через apt: проект использует пакет из своего окружения.

Windows (NVIDIA GPU / CUDA)

python -m venv venv
venv\Scripts\activate
pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements.txt


Установка MQTT-брокера Mosquitto (опционально, без него работает HTTP-фоллбэк):

winget install EclipseFoundation.Mosquitto


macOS (Apple Silicon / MPS)

python3 -m venv venv
source venv/bin/activate
pip install torch==2.5.1 torchvision==0.20.1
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

### Пульт оператора

Интерфейс доступен по адресу `http://localhost:8000` после запуска Backend.

- **Мониторинг:** видеопоток, состояние подключений, FPS, проверка тревоги и последние инциденты.
- **Параметры детекции:** выбор серверной веб-камеры или загрузка видео, порог уверенности, фильтры зоны и униформы, демонстрационный режим. Изменения фильтров применяются кнопкой «Применить настройки».
- **Зона охраны:** выберите «Настроить зону» и поставьте минимум три точки на видео. Enter сохраняет полигон, Escape отменяет, правая кнопка мыши или Backspace удаляет последнюю точку. Внутри зоны тревоги подавляются.
- **Архив:** поиск, фильтр по статусу и просмотр снимка для последних 50 инцидентов.
- **Оповещения:** журнал локальной эмуляции 112, ГБР и мессенджера. Реальные вызовы служб не выполняются.

Видеопоток и состояние Edge проходят через Backend (`/api/edge/video_feed`, `/api/edge/status`), поэтому в браузере используется один адрес. Если Edge работает на другой машине, задайте его адрес в `EDGE_HTTP_URL` в `backend/main.py`. При отсутствии Edge интерфейс показывает состояние подключения; анализ видео требует запущенного Edge-узла и весов модели.

Таймер верификации управляется сервером. После перезагрузки панели отображается оставшееся время; если оператор не принимает решение за 10 секунд, Backend автоматически запускает эмуляцию оповещений.

### Проверка интерфейса и API

Frontend не требует Node.js или установки npm-пакетов. Для API-тестов в Python-окружении с зависимостями Backend установите `httpx` и выполните:

```bash
pip install httpx
python -m unittest discover -s tests -v
```

Тесты используют временную SQLite-базу и подменяют подключение к Edge/MQTT. Веса YOLO и камера для них не нужны.
