"""Operator API regressions. Run: python -m unittest discover -s tests -v."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from fastapi.testclient import TestClient

from backend import database, main


class OperatorAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = patch.object(database, "DB_PATH", Path(self.temp.name) / "incidents.db")
        self.db.start()
        self.mqtt = patch.object(main, "setup_mqtt")
        self.mqtt.start()
        main.active_alert = None
        main.active_timer_task = None
        main.mqtt_client = None
        main.mqtt_connected = False
        self.client = TestClient(main.app)
        self.client.__enter__()

    def tearDown(self):
        if main.active_timer_task:
            self.client.portal.call(main.active_timer_task.cancel)
        self.client.__exit__(None, None, None)
        main.active_alert = None
        main.active_timer_task = None
        self.db.stop()
        self.mqtt.stop()
        self.temp.cleanup()

    def alert(self):
        response = self.client.post("/api/edge/alert", json={
            "weapon_class": "Handgun", "confidence": 0.91,
            "camera_id": "CAM-01", "location": "Главный вход",
        })
        self.assertEqual(response.status_code, 200)
        return self.client.get("/api/state").json()["active_alert"]

    def test_frontend_and_assets_are_served_without_cdn(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/static/app.js", page.text)
        self.assertNotIn("cdn.tailwindcss.com", page.text)
        for path in ("/static/app.js", "/static/styles.css"):
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_restored_alert_uses_remaining_server_time(self):
        self.alert()
        main.verification_deadline = time.monotonic() + 3.2
        state = self.client.get("/api/state").json()
        self.assertIn(state["seconds_left"], (3, 4))
        self.assertEqual(state["active_alert"]["weapon_class"], "Handgun")

    def test_stale_actions_do_not_cancel_another_incident(self):
        incident = self.alert()
        timer = main.active_timer_task
        for action in ("confirm", "dismiss"):
            response = self.client.post(f"/api/incidents/{incident['id'] + 1}/{action}")
            self.assertEqual(response.status_code, 409)
            self.assertEqual(main.active_alert["id"], incident["id"])
            self.assertIs(main.active_timer_task, timer)
            self.assertFalse(timer.cancelled())

    def test_confirm_dispatches_and_cannot_be_repeated(self):
        incident = self.alert()
        path = f"/api/incidents/{incident['id']}/confirm"
        self.assertEqual(self.client.post(path).status_code, 200)
        state = self.client.get("/api/state").json()
        self.assertIsNone(state["active_alert"])
        self.assertIsNone(state["seconds_left"])
        self.assertEqual(state["incidents"][0]["status"], "CONFIRMED")
        self.assertEqual(len(state["emergency_logs"]), 4)
        self.assertEqual(self.client.post(path).status_code, 409)
        self.assertEqual(len(self.client.get("/api/state").json()["emergency_logs"]), 4)

    def test_dismiss_updates_archive(self):
        incident = self.alert()
        response = self.client.post(f"/api/incidents/{incident['id']}/dismiss")
        self.assertEqual(response.status_code, 200)
        state = self.client.get("/api/state").json()
        self.assertIsNone(state["active_alert"])
        self.assertEqual(state["incidents"][0]["status"], "FALSE_POSITIVE")
        self.assertEqual(len(state["emergency_logs"]), 1)

    @patch.object(main.requests, "post", side_effect=requests.ConnectionError)
    def test_unreachable_edge_is_not_reported_as_applied(self, _request):
        self.assertEqual(self.client.post("/api/edge/config", json={"confidence": 0.6}).status_code, 503)

    @patch.object(main.requests, "post", side_effect=requests.ConnectionError)
    def test_mqtt_delivery_is_queued_until_acknowledged(self, _request):
        main.mqtt_client = Mock()
        main.mqtt_client.publish.return_value = SimpleNamespace(rc=0)
        main.mqtt_connected = True
        response = self.client.post("/api/edge/config", json={"confidence": 0.6})
        self.assertEqual(response.json()["status"], "queued")

    @patch.object(main.requests, "post")
    def test_http_config_reports_acknowledged_edge_state(self, request):
        request.return_value.json.return_value = {"state": {"confidence": 0.6}}
        result = self.client.post("/api/edge/config", json={"confidence": 0.6}).json()
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["state"]["confidence"], 0.6)

    @patch.object(main.requests, "get")
    def test_same_origin_stream_preserves_boundary_and_closes_upstream(self, request):
        upstream = request.return_value
        upstream.headers = {"content-type": "multipart/x-mixed-replace; boundary=frame"}
        upstream.iter_content.return_value = iter([b"--frame\r\nContent-Type: image/jpeg\r\n\r\nJPEG\r\n"])
        response = self.client.get("/api/edge/video_feed")
        self.assertEqual(response.status_code, 200)
        self.assertIn("boundary=frame", response.headers["content-type"])
        self.assertIn(b"JPEG", response.content)
        upstream.close.assert_called_once()

    @patch.object(main.requests, "get", side_effect=requests.ConnectionError)
    def test_edge_status_and_stream_fail_gracefully(self, _request):
        self.assertEqual(self.client.get("/api/edge/status").status_code, 503)
        self.assertEqual(self.client.get("/api/edge/video_feed").status_code, 503)


if __name__ == "__main__":
    unittest.main()
