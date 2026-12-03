'use strict';

const $ = (id) => document.getElementById(id);
const state = {
  backend: false, edge: null, socket: false, stream: false,
  incidents: [], logs: [], activeAlert: null, secondsLeft: null,
  dirty: false, saving: false, uploading: false, drawing: false,
  points: [], cursor: null, configRevision: 0, eventRevision: 0,
};
const statusNames = {
  PENDING: 'Ожидает проверки', CONFIRMED: 'Подтверждён',
  AUTO_CONFIRMED: 'Автоэскалация', FALSE_POSITIVE: 'Ложное срабатывание',
};
const weaponNames = {
  'automatic rifle': 'Автоматическая винтовка', handgun: 'Пистолет', knife: 'Нож',
  shotgun: 'Дробовик', smg: 'Пистолет-пулемёт', sniper: 'Снайперская винтовка',
  sword: 'Меч', bazooka: 'Базука', 'grenade launcher': 'Гранатомёт',
  'weapon (demo)': 'Телефон · демо', 'cell phone': 'Телефон · демо',
};
let socket;
let socketRetry;
let streamRetry;
let toastTimer;
let loadingState = false;
let loadingEdge = false;
let actionBusy = false;

function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.classList.add('icon');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function weaponName(value) {
  return weaponNames[String(value).toLowerCase()] || value || 'Неизвестный объект';
}
function percentage(value) {
  return `${Math.round(Number(value || 0) * 100)}%`;
}
function timeLabel(value, full = false) {
  const date = new Date(String(value).replace(' ', 'T'));
  if (Number.isNaN(date.getTime())) return String(value || '—');
  return full ? date.toLocaleString('ru-RU') : date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
}
function snapshotUrl(value) {
  // Snapshots are local uploads. Never render arbitrary URLs from event payloads.
  try {
    const url = new URL(value, location.origin);
    return url.origin === location.origin && url.pathname.startsWith('/uploads/') ? url.href : null;
  } catch { return null; }
}
function badge(status) {
  const known = Object.hasOwn(statusNames, status);
  return el('span', `status-badge ${known ? status : ''}`, statusNames[status] || status || 'Неизвестно');
}
function emptyState(symbol, title, description) {
  const box = el('div', 'empty-state');
  box.append(icon(symbol), el('strong', '', title), el('p', '', description));
  return box;
}
function toast(message, error = false) {
  clearTimeout(toastTimer);
  $('toast').textContent = message;
  $('toast').className = `toast${error ? ' error' : ''}`;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, error ? 7000 : 4500);
}
async function api(path, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.body instanceof FormData ? 120000 : 10000);
  try {
    const response = await fetch(path, { ...options, signal: controller.signal, cache: 'no-store' });
    let body;
    try { body = await response.json(); } catch { body = {}; }
    if (!response.ok) {
      const error = new Error(typeof body.detail === 'string' ? body.detail : `Ошибка сервера (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return body;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('Время ожидания истекло. Проверьте подключение.');
    if (error instanceof TypeError) throw new Error('Нет связи с сервером. Проверьте подключение.');
    throw error;
  } finally { clearTimeout(timer); }
}
function postConfig(config) {
  return api('/api/edge/config', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(config),
  });
}

function switchView() {
  const requested = location.hash.slice(1);
  const view = ['monitor', 'archive', 'dispatch'].includes(requested) ? requested : 'monitor';
  const names = { monitor: 'Мониторинг', archive: 'Архив инцидентов', dispatch: 'Оповещения' };
  document.querySelectorAll('.view').forEach(node => { node.hidden = node.id !== `view-${view}`; });
  document.querySelectorAll('[data-view]').forEach(node => {
    node.classList.toggle('active', node.dataset.view === view);
    if (node.dataset.view === view) node.setAttribute('aria-current', 'page');
    else node.removeAttribute('aria-current');
  });
  $('breadcrumbView').textContent = names[view];
  document.title = `AegisEdge — ${names[view]}`;
  if (view === 'monitor') resizeCanvas();
}
function health(id, label, good) {
  $(id).textContent = label;
  $(id).className = `health-value ${good ? 'good' : 'bad'}`;
}
function updateConnectionUI() {
  health('backendHealth', state.backend ? 'На связи' : 'Нет связи', state.backend);
  health('edgeHealth', state.edge ? 'На связи' : 'Нет связи', Boolean(state.edge));
  health('socketHealth', state.socket ? 'На связи' : 'Нет связи', state.socket);
  const available = state.backend && state.edge && state.socket && state.stream;
  const status = $('overallStatus');
  status.className = `status-pill ${state.activeAlert ? 'danger' : available ? 'good' : 'warn'}`;
  status.lastElementChild.textContent = state.activeAlert ? 'Требуется проверка' : available ? 'Система на связи' : state.backend ? 'Частичное подключение' : 'Нет соединения';
  $('connectionBanner').hidden = state.backend && state.socket;
  $('cameraCount').textContent = state.edge && state.stream ? '1' : '0';
  $('cameraStatNote').textContent = state.edge && state.stream ? 'Главный вход · CAM-01' : 'Нет видеопотока';
  $('fpsValue').textContent = state.edge ? Number(state.edge.fps || 0).toFixed(1) : '—';
  $('deviceValue').textContent = state.edge ? `YOLOv8 · ${state.edge.device || 'Edge'}` : 'YOLOv8 · Edge';
  $('idleTitle').textContent = available ? 'Наблюдение активно' : 'Ожидание подключения';
  $('idleDescription').textContent = available
    ? 'Активных тревог нет. Новые обнаружения появятся здесь.'
    : 'Для наблюдения нужны сервер, Edge-узел и канал событий.';
  $('settingsFields').disabled = !state.edge || state.saving;
  $('drawZoneButton').disabled = !state.edge || !state.stream || state.drawing;
  $('clearZoneButton').disabled = !state.edge || !state.edge.guard_zone?.length || state.saving;
  $('applySettingsButton').disabled = !state.edge || !state.dirty || state.saving;
  $('webcamButton').disabled = state.saving || state.uploading;
  $('videoDemoLabel').hidden = !state.edge?.demo_mode;
  $('sourceBadge').textContent = state.edge ? state.edge.source === 'webcam' ? 'КАМЕРА' : 'ВИДЕОФАЙЛ' : 'НЕ ПОДКЛЮЧЁН';
  $('videoSourceLabel').textContent = state.edge ? state.edge.source === 'webcam' ? 'CAM-01 / ГЛАВНЫЙ ВХОД' : 'ВИДЕОФАЙЛ / АНАЛИЗ' : 'ИСТОЧНИК НЕ ПОДКЛЮЧЁН';
  $('webcamButton').classList.toggle('selected', state.edge?.source === 'webcam');
  $('fileSourceButton').classList.toggle('selected', Boolean(state.edge && state.edge.source !== 'webcam'));
  if (!state.edge && !state.dirty) $('saveStatus').textContent = 'Ожидание Edge-узла';
}
function renderStats() {
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const todayCount = state.incidents.filter(item => String(item.timestamp).startsWith(today)).length;
  $('todayCount').textContent = todayCount >= 50 ? '50+' : todayCount;
  $('pendingStat').textContent = state.activeAlert ? '1 ожидает проверки' : 'Нет активных тревог';
  $('archiveCount').textContent = state.incidents.length;
  $('recentCount').textContent = state.incidents.length;
}
function renderRecent() {
  const box = $('recentIncidents');
  box.replaceChildren();
  if (!state.incidents.length) {
    box.append(emptyState('archive', 'Инцидентов пока нет', 'Здесь появятся обнаружения с камеры и результаты их проверки.'));
    return;
  }
  state.incidents.slice(0, 4).forEach(item => {
    const row = el('div', 'recent-row');
    const type = el('span', 'incident-type-icon'); type.append(icon('alert'));
    const info = el('div', 'recent-info');
    info.append(el('strong', '', weaponName(item.weapon_class)), el('small', '', `${item.camera_id} · ${item.location}`));
    row.append(type, info, el('span', 'recent-time', timeLabel(item.timestamp)), badge(item.status));
    box.append(row);
  });
}
function renderArchive() {
  const query = $('archiveSearch').value.trim().toLocaleLowerCase('ru');
  const status = $('archiveFilter').value;
  const items = state.incidents.filter(item => (status === 'all' || item.status === status) &&
    `${item.id} ${item.weapon_class} ${weaponName(item.weapon_class)} ${item.camera_id} ${item.location}`.toLocaleLowerCase('ru').includes(query));
  $('archiveBody').replaceChildren();
  items.forEach(item => {
    const row = document.createElement('tr');
    const name = el('td'); name.append(el('strong', '', weaponName(item.weapon_class)), el('small', '', `Инцидент #${item.id}`));
    const camera = el('td'); camera.append(el('strong', '', item.camera_id), el('small', '', item.location));
    const statusCell = el('td'); statusCell.append(badge(item.status));
    const snapshotCell = el('td');
    if (snapshotUrl(item.image_path)) {
      const button = el('button', 'snapshot-link', 'Посмотреть');
      button.addEventListener('click', () => openSnapshot(item));
      snapshotCell.append(button);
    } else snapshotCell.textContent = '—';
    row.append(name, el('td', '', timeLabel(item.timestamp, true)), camera,
      el('td', '', percentage(item.confidence)), statusCell, snapshotCell);
    $('archiveBody').append(row);
  });
  $('archiveEmpty').hidden = Boolean(items.length);
  $('archiveEmpty').replaceChildren(emptyState('search',
    state.incidents.length ? 'Ничего не найдено' : 'Архив пока пуст',
    state.incidents.length ? 'Попробуйте другой запрос или выберите все статусы.' : 'Обнаруженные инциденты будут сохраняться здесь.'));
  $('archiveSummary').textContent = `Показано ${items.length} из ${state.incidents.length} последних инцидентов`;
}
function dispatchMessage(log) {
  const payload = log.payload || {};
  return payload.text || payload.action || payload.status || payload.trigger || 'Событие протокола оповещения';
}
function renderDispatch() {
  const box = $('dispatchList'); box.replaceChildren();
  if (!state.logs.length) {
    const panel = el('div', 'panel');
    panel.append(emptyState('radio', 'Оповещений пока нет', 'Журнал заполнится при обнаружении угрозы и запуске экстренного протокола.'));
    box.append(panel); return;
  }
  state.logs.forEach(log => {
    const card = el('article', 'dispatch-card');
    const header = document.createElement('header');
    const symbol = el('span'); symbol.append(icon('radio'));
    const label = el('div'); label.append(el('h2', '', log.channel), el('small', '', `Инцидент #${log.incident_id} · Эмуляция`));
    header.append(symbol, label, el('time', '', timeLabel(log.timestamp, true)));
    const details = document.createElement('details');
    details.append(el('summary', '', 'Данные сообщения'), el('pre', '', JSON.stringify(log.payload, null, 2)));
    card.append(header, el('p', '', dispatchMessage(log)), details);
    box.append(card);
  });
}
function renderAlert() {
  const incident = state.activeAlert;
  $('globalAlert').hidden = !incident;
  $('verificationIdle').hidden = Boolean(incident);
  $('activeAlert').hidden = !incident;
  $('verificationCard').classList.toggle('alarming', Boolean(incident));
  if (incident) {
    $('alertWeapon').textContent = weaponName(incident.weapon_class);
    $('alertLocation').textContent = `${incident.camera_id} · ${incident.location}`;
    $('alertConfidence').textContent = `Уверенность модели: ${percentage(incident.confidence)}`;
    const url = snapshotUrl(incident.image_path);
    if (url) $('alertImage').src = url;
    else $('alertImage').removeAttribute('src');
    $('alertImage').hidden = !url;
    $('alertImageButton').disabled = !url;
    updateTimer(state.secondsLeft);
  }
  $('confirmAlertButton').disabled = actionBusy || !state.backend || !state.socket;
  $('dismissAlertButton').disabled = actionBusy || !state.backend || !state.socket;
  renderStats();
  updateConnectionUI();
}
function updateTimer(seconds) {
  // Only the server decides when an incident escalates.
  state.secondsLeft = seconds;
  $('secondsLeft').textContent = Number.isFinite(seconds) ? Math.max(0, seconds) : '—';
  $('timerProgress').style.width = `${Number.isFinite(seconds) ? Math.min(100, Math.max(0, seconds / 10 * 100)) : 0}%`;
}
async function loadState(reportError = false) {
  if (loadingState) return;
  loadingState = true;
  const revision = state.eventRevision;
  try {
    const data = await api('/api/state');
    state.backend = true;
    // Do not overwrite a newer WebSocket event with an older HTTP response.
    if (revision !== state.eventRevision) return;
    state.incidents = data.incidents || [];
    state.logs = data.emergency_logs || [];
    state.activeAlert = data.active_alert || null;
    state.secondsLeft = data.seconds_left;
    health('transportHealth', data.mqtt_connected ? 'MQTT' : 'HTTP', true);
    renderAlert(); renderRecent(); renderArchive(); renderDispatch();
    $('lastSync').textContent = `Обновлено в ${new Date().toLocaleTimeString('ru-RU')}`;
  } catch (error) {
    state.backend = false;
    if (reportError) toast(error.message, true);
  } finally {
    loadingState = false;
    updateConnectionUI();
    $('confirmAlertButton').disabled = actionBusy || !state.backend || !state.socket;
    $('dismissAlertButton').disabled = actionBusy || !state.backend || !state.socket;
  }
}
function connectSocket() {
  clearTimeout(socketRetry);
  socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`);
  socket.onopen = () => {
    state.socket = true;
    updateConnectionUI();
    loadState();
  };
  socket.onmessage = event => {
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === 'TIMER_TICK') {
      if (state.activeAlert?.id === message.incident_id) updateTimer(message.seconds_left);
      else loadState();
      return;
    }
    if (!['NEW_ALERT', 'EMERGENCY_DISPATCHED', 'ALERT_DISMISSED'].includes(message.type)) return;
    state.eventRevision++;
    if (message.type === 'NEW_ALERT') {
      state.activeAlert = message.incident;
      state.secondsLeft = message.timeout;
      state.incidents = [message.incident, ...state.incidents.filter(i => i.id !== message.incident.id)].slice(0, 50);
      if (message.push_log) state.logs = [message.push_log, ...state.logs.filter(l => l.id !== message.push_log.id)].slice(0, 50);
    } else {
      const id = message.incident?.id || message.incident_id;
      if (state.activeAlert?.id === id) state.activeAlert = null;
      state.incidents = state.incidents.map(item => item.id === id ? { ...item, status: message.incident?.status || 'FALSE_POSITIVE' } : item);
      if (message.logs) state.logs = [...message.logs, ...state.logs].sort((a, b) => b.id - a.id).slice(0, 50);
      toast(message.type === 'ALERT_DISMISSED' ? `Инцидент #${id}: ложное срабатывание` : `Инцидент #${id}: протокол оповещения эмулирован`);
    }
    renderAlert(); renderRecent(); renderArchive(); renderDispatch();
    loadState();
  };
  socket.onclose = () => {
    state.socket = false;
    if (state.activeAlert) updateTimer(null);
    renderAlert();
    socketRetry = setTimeout(connectSocket, 2500);
  };
  socket.onerror = () => socket.close();
}
async function resolveAlert(action) {
  if (!state.activeAlert || actionBusy) return;
  actionBusy = true; renderAlert();
  try {
    await api(`/api/incidents/${state.activeAlert.id}/${action}`, { method: 'POST' });
    await loadState();
  } catch (error) {
    toast(error.message, true);
    if (error.status === 409) await loadState();
  } finally { actionBusy = false; renderAlert(); }
}

function syncSettings(edge) {
  $('confidenceSlider').value = Math.round(edge.confidence * 100);
  updateConfidence();
  $('guardZoneToggle').checked = Boolean(edge.use_guard_zone);
  $('uniformToggle').checked = Boolean(edge.use_uniform_filter);
  $('demoToggle').checked = Boolean(edge.demo_mode);
  $('zoneSummary').textContent = edge.guard_zone?.length >= 3 ? `Полигон · вершин: ${edge.guard_zone.length}` : 'Зона не задана';
  if (!state.saving) $('saveStatus').textContent = 'Синхронизировано с Edge-узлом';
  if (edge.source !== 'webcam') {
    $('uploadTitle').textContent = String(edge.source).split(/[\\/]/).pop();
    $('uploadDescription').textContent = 'Текущий источник · нажмите для замены';
  } else {
    $('uploadTitle').textContent = 'Загрузить видео';
    $('uploadDescription').textContent = 'Перетащите файл или выберите его';
  }
}
async function loadEdge() {
  if (loadingEdge) return;
  loadingEdge = true;
  const revision = state.configRevision;
  try {
    const edge = await api('/api/edge/status');
    if (revision !== state.configRevision) return;
    state.edge = edge;
    if (!state.dirty && !state.saving && !state.uploading) syncSettings(edge);
    if (!state.stream && !streamRetry) startStream();
  } catch {
    state.edge = null;
    if (state.drawing) stopDrawing();
    setStream(false);
    $('videoEmptyTitle').textContent = 'Нет связи с Edge-узлом';
    $('videoEmptyText').textContent = 'Запустите Edge-узел, чтобы подключить камеру и анализ видео.';
  } finally { loadingEdge = false; updateConnectionUI(); }
}
function setStream(connected) {
  state.stream = connected;
  $('videoStream').hidden = !connected;
  $('videoPlaceholder').hidden = connected;
  $('streamStatus').textContent = connected ? 'В ЭФИРЕ' : 'НЕТ СИГНАЛА';
  $('streamStatus').className = `stream-status${connected ? ' live' : ''}`;
  if (!connected && state.drawing) stopDrawing();
  updateConnectionUI();
}
function startStream() {
  clearTimeout(streamRetry); streamRetry = null;
  if (!state.edge) return;
  $('videoStream').src = `/api/edge/video_feed?t=${Date.now()}`;
}
$('videoStream').addEventListener('load', () => {
  clearTimeout(streamRetry); streamRetry = null;
  setStream(true); resizeCanvas();
});
$('videoStream').addEventListener('error', () => {
  setStream(false);
  $('videoEmptyTitle').textContent = 'Видеопоток недоступен';
  $('videoEmptyText').textContent = 'Проверьте источник видео. Подключение повторится автоматически.';
  clearTimeout(streamRetry);
  streamRetry = setTimeout(startStream, 5000);
});
function updateConfidence() {
  const value = Number($('confidenceSlider').value);
  $('confidenceValue').replaceChildren(document.createTextNode(String(value)), el('span', '', '%'));
  $('confidenceSlider').style.setProperty('--range', `${(value - 10) / 85 * 100}%`);
}
function markDirty() {
  state.dirty = true;
  $('saveStatus').textContent = 'Есть несохранённые изменения';
  $('saveStatus').classList.remove('error');
  updateConnectionUI();
}
async function saveSettings(event) {
  event.preventDefault();
  if (!state.edge || state.saving) return;
  state.saving = true; state.configRevision++;
  updateConnectionUI(); $('saveStatus').textContent = 'Отправляем настройки…';
  try {
    const result = await postConfig({
      confidence: Number($('confidenceSlider').value) / 100,
      use_guard_zone: $('guardZoneToggle').checked,
      use_uniform_filter: $('uniformToggle').checked,
      demo_mode: $('demoToggle').checked,
    });
    state.dirty = false;
    if (result.state) { state.edge = result.state; syncSettings(result.state); }
    $('saveStatus').textContent = result.status === 'queued' ? 'Отправлено по MQTT · ждём подтверждения' : 'Настройки применены';
    toast(result.status === 'queued' ? 'Настройки отправлены по MQTT' : 'Настройки детекции применены');
  } catch (error) {
    $('saveStatus').textContent = error.message;
    $('saveStatus').classList.add('error');
    toast(error.message, true);
  } finally { state.saving = false; updateConnectionUI(); }
}
async function setWebcam() {
  if (state.uploading || state.saving) return;
  state.saving = true; state.configRevision++; updateConnectionUI();
  try {
    const result = await postConfig({ source: 'webcam' });
    if (result.state) state.edge = result.state;
    toast(result.status === 'queued' ? 'Запрос на переключение отправлен по MQTT' : 'Источник переключён на веб-камеру');
    setStream(false); startStream();
  } catch (error) { toast(error.message, true); }
  finally { state.saving = false; await loadEdge(); updateConnectionUI(); }
}
async function uploadVideo(file) {
  if (!file || state.uploading || state.saving) return;
  if (!/\.(mp4|webm|mov|avi)$/i.test(file.name)) { toast('Выберите видео в формате MP4, WEBM, MOV или AVI.', true); return; }
  state.uploading = true; state.configRevision++;
  $('uploadArea').classList.add('uploading'); $('uploadArea').setAttribute('aria-busy', 'true');
  $('videoUpload').disabled = true;
  $('uploadTitle').textContent = 'Загрузка видео…';
  $('uploadDescription').textContent = file.name;
  updateConnectionUI();
  const data = new FormData(); data.append('file', file);
  try {
    const result = await api('/api/upload_video', { method: 'POST', body: data });
    if (result.state) state.edge = result.state;
    toast(result.status === 'queued' ? 'Видео загружено. Источник отправлен по MQTT.' : `Видео «${result.filename}» подключено`);
    setStream(false); startStream();
  } catch (error) { toast(error.message, true); }
  finally {
    state.uploading = false;
    $('uploadArea').classList.remove('uploading'); $('uploadArea').removeAttribute('aria-busy');
    $('videoUpload').disabled = false; $('videoUpload').value = '';
    if (!state.edge) { $('uploadTitle').textContent = 'Загрузить видео'; $('uploadDescription').textContent = 'Перетащите файл или выберите его'; }
    await loadEdge(); updateConnectionUI();
  }
}

// Coordinates are normalized to the actual contained image, excluding letterboxing.
const canvas = $('zoneCanvas');
const context = canvas.getContext('2d');
function videoBounds() {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const image = $('videoStream');
  const scale = Math.min(width / (image.naturalWidth || width), height / (image.naturalHeight || height));
  const w = (image.naturalWidth || width) * scale, h = (image.naturalHeight || height) * scale;
  return { x: (width - w) / 2, y: (height - h) / 2, w, h };
}
function resizeCanvas() {
  if (!state.drawing) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(canvas.clientWidth * ratio);
  canvas.height = Math.round(canvas.clientHeight * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  drawPolygon();
}
function startDrawing() {
  if (!state.edge || !state.stream) return;
  state.drawing = true; state.points = []; state.cursor = null;
  canvas.hidden = false; $('zoneToolbar').hidden = false;
  $('videoContainer').classList.add('drawing');
  resizeCanvas(); updateConnectionUI(); canvas.focus();
}
function stopDrawing() {
  state.drawing = false; state.points = []; state.cursor = null;
  canvas.hidden = true; $('zoneToolbar').hidden = true;
  $('videoContainer').classList.remove('drawing'); updateConnectionUI();
}
function drawPolygon() {
  const { x, y, w, h } = videoBounds();
  context.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  $('saveZoneButton').disabled = state.points.length < 3 || state.saving;
  $('zoneHint').textContent = state.points.length ? `Точек: ${state.points.length} · Enter — сохранить · Esc — отменить` : 'Укажите минимум 3 точки на изображении';
  if (!state.points.length) return;
  context.beginPath();
  state.points.forEach(([px, py], index) => {
    if (index === 0) context.moveTo(x + px * w, y + py * h);
    else context.lineTo(x + px * w, y + py * h);
  });
  if (state.points.length >= 3) { context.closePath(); context.fillStyle = '#c8f36b29'; context.fill(); }
  context.strokeStyle = '#c8f36b'; context.lineWidth = 2; context.stroke();
  if (state.cursor) {
    const last = state.points.at(-1);
    context.beginPath(); context.moveTo(x + last[0] * w, y + last[1] * h);
    context.lineTo(state.cursor.x, state.cursor.y); context.setLineDash([5, 5]); context.stroke(); context.setLineDash([]);
  }
  state.points.forEach(([px, py]) => {
    context.beginPath(); context.arc(x + px * w, y + py * h, 4, 0, Math.PI * 2);
    context.fillStyle = '#dcff99'; context.fill();
  });
}
canvas.addEventListener('pointerdown', event => {
  if (!state.drawing || state.saving || event.button !== 0) return;
  const rect = canvas.getBoundingClientRect();
  const px = event.clientX - rect.left, py = event.clientY - rect.top;
  const { x, y, w, h } = videoBounds();
  if (px < x || py < y || px > x + w || py > y + h) return;
  state.points.push([(px - x) / w, (py - y) / h]);
  drawPolygon();
});
canvas.addEventListener('pointermove', event => {
  const rect = canvas.getBoundingClientRect();
  state.cursor = { x: event.clientX - rect.left, y: event.clientY - rect.top };
  if (state.drawing) drawPolygon();
});
canvas.addEventListener('pointerleave', () => { state.cursor = null; if (state.drawing) drawPolygon(); });
canvas.addEventListener('contextmenu', event => { if (state.drawing) { event.preventDefault(); undoPoint(); } });
function undoPoint() { if (!state.saving) { state.points.pop(); drawPolygon(); } }
async function saveZone(clear = false) {
  if (state.saving || (!clear && state.points.length < 3)) return;
  state.saving = true; state.configRevision++; updateConnectionUI();
  $('saveZoneButton').disabled = true;
  try {
    const result = await postConfig(clear ? { guard_zone: [] } : { guard_zone: state.points.map(point => [...point]), use_guard_zone: true });
    if (result.state) {
      state.edge = result.state;
      $('zoneSummary').textContent = result.state.guard_zone?.length >= 3 ? `Полигон · вершин: ${result.state.guard_zone.length}` : 'Зона не задана';
      if (!clear) $('guardZoneToggle').checked = true;
    }
    stopDrawing();
    toast(result.status === 'queued' ? 'Зона отправлена по MQTT · ожидаем подтверждения' : clear ? 'Зона охраны сброшена' : 'Зона сохранена. Тревоги внутри полигона подавляются.');
  } catch (error) { toast(error.message, true); }
  finally { state.saving = false; updateConnectionUI(); if (state.drawing) drawPolygon(); }
}

function openSnapshot(incident) {
  const url = snapshotUrl(incident?.image_path);
  if (!url) { toast('Снимок недоступен', true); return; }
  $('snapshotImage').src = url;
  $('snapshotTitle').textContent = `Инцидент #${incident.id} · ${weaponName(incident.weapon_class)}`;
  $('snapshotDetails').textContent = `${timeLabel(incident.timestamp, true)} · ${incident.location} · ${percentage(incident.confidence)}`;
  $('snapshotDialog').showModal();
}
$('snapshotImage').addEventListener('error', () => { $('snapshotDialog').close(); toast('Не удалось загрузить снимок', true); });
$('alertImage').addEventListener('error', () => { $('alertImage').hidden = true; });
$('aboutButton').addEventListener('click', () => $('aboutDialog').showModal());
document.querySelectorAll('[data-close-dialog]').forEach(button => button.addEventListener('click', () => $(button.dataset.closeDialog).close()));
document.querySelectorAll('dialog').forEach(dialog => dialog.addEventListener('click', event => { if (event.target === dialog) { const rect = dialog.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close(); } }));
$('globalAlert').addEventListener('click', () => { location.hash = 'monitor'; $('verificationCard').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'center' }); });
$('confirmAlertButton').addEventListener('click', () => resolveAlert('confirm'));
$('dismissAlertButton').addEventListener('click', () => resolveAlert('dismiss'));
$('alertImageButton').addEventListener('click', () => openSnapshot(state.activeAlert));
$('archiveSearch').addEventListener('input', renderArchive);
$('archiveFilter').addEventListener('change', renderArchive);
$('refreshArchiveButton').addEventListener('click', () => loadState(true));
$('settingsForm').addEventListener('submit', saveSettings);
$('confidenceSlider').addEventListener('input', () => { updateConfidence(); markDirty(); });
['guardZoneToggle', 'uniformToggle', 'demoToggle'].forEach(id => $(id).addEventListener('change', markDirty));
$('webcamButton').addEventListener('click', setWebcam);
$('fileSourceButton').addEventListener('click', () => $('videoUpload').click());
$('videoUpload').addEventListener('change', event => uploadVideo(event.target.files[0]));
$('uploadArea').addEventListener('dragover', event => { event.preventDefault(); $('uploadArea').classList.add('dragging'); });
$('uploadArea').addEventListener('dragleave', () => $('uploadArea').classList.remove('dragging'));
$('uploadArea').addEventListener('drop', event => { event.preventDefault(); $('uploadArea').classList.remove('dragging'); uploadVideo(event.dataTransfer.files[0]); });
$('retryStreamButton').addEventListener('click', async () => { await loadState(true); await loadEdge(); startStream(); });
$('fullscreenButton').addEventListener('click', async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await $('videoContainer').requestFullscreen();
  } catch { toast('Полноэкранный режим недоступен в этом браузере', true); }
});
$('drawZoneButton').addEventListener('click', startDrawing);
$('cancelZoneButton').addEventListener('click', stopDrawing);
$('undoZoneButton').addEventListener('click', undoPoint);
$('saveZoneButton').addEventListener('click', () => saveZone());
$('clearZoneButton').addEventListener('click', () => saveZone(true));
window.addEventListener('keydown', event => {
  if (!state.drawing || state.saving) return;
  if (event.key === 'Escape') { event.preventDefault(); stopDrawing(); }
  if (event.key === 'Enter' && event.target === canvas) { event.preventDefault(); saveZone(); }
  if (event.key === 'Backspace' && event.target === canvas) { event.preventDefault(); undoPoint(); }
});
window.addEventListener('resize', resizeCanvas);
document.addEventListener('fullscreenchange', resizeCanvas);
window.addEventListener('hashchange', switchView);
window.addEventListener('online', () => { loadState(); loadEdge(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) { loadState(); loadEdge(); } });
function updateClock() { $('wallClock').textContent = new Date().toLocaleTimeString('ru-RU'); }
updateClock(); updateConfidence(); switchView();
renderRecent(); renderArchive(); renderDispatch();
loadState(); loadEdge(); connectSocket();
setInterval(updateClock, 1000);
setInterval(() => { if (!document.hidden) { loadState(); loadEdge(); } }, 5000);
