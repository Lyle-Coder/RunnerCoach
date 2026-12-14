"""appapi 里华为 Health Kit 的桥接回归：不联网。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from garmin_cn import appapi as A
from garmin_cn import hwhealth as H

CFG = {
    "HW_HEALTH_CLIENT_ID": "test-client",
    "HW_HEALTH_CLIENT_SECRET": "test-secret",
    "HW_HEALTH_REDIRECT_URI": "https://runnercoach.cn/app/huawei/callback",
}


class HwHealthBridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patch = patch.object(A, "HOME", self.home)
        self.patch.start()
        os.environ.update(CFG)
        A.hwhealth_login_cancel()

    def tearDown(self):
        A.hwhealth_login_cancel()
        self.patch.stop()
        self.tmp.cleanup()
        for k in CFG:
            os.environ.pop(k, None)

    def start(self):
        r = A.hwhealth_login_start()
        self.assertTrue(r["ok"], r)
        q = parse_qs(urlsplit(r["url"]).query)
        return q["state"][0]

    def test_start_and_callback(self):
        state = self.start()
        cb = CFG["HW_HEALTH_REDIRECT_URI"] + "?code=c1&state=" + state
        with patch.object(H, "_http_form", return_value={
                "access_token": "at", "refresh_token": "rt", "expires_in": 3600}):
            r = A.hwhealth_login_finish(cb)
        self.assertTrue(r["ok"], r)
        self.assertTrue(H.HwHealthCloud(self.home).load())
        st = A.hwhealth_status()
        self.assertTrue(st["configured"])
        self.assertTrue(st["logged_in"])
        self.assertNotIn("test-secret", json.dumps(st))
        self.assertNotIn("at", json.dumps(st))

    def test_wrong_state_rejected(self):
        self.start()
        cb = CFG["HW_HEALTH_REDIRECT_URI"] + "?code=c1&state=wrong"
        r = A.hwhealth_login_finish(cb)
        self.assertFalse(r["ok"])
        self.assertFalse(H.HwHealthCloud(self.home).load())

    def test_callback_survives_process_boundary(self):
        """网页版 start 和 finish 是两个子进程，state 必须落盘。"""
        state = self.start()
        with A._HWH_LOGIN["lock"]:
            A._HWH_LOGIN.update(state="", started=0)
        cb = CFG["HW_HEALTH_REDIRECT_URI"] + "?code=c1&state=" + state
        with patch.object(H, "_http_form", return_value={
                "access_token": "at", "expires_in": 3600}):
            r = A.hwhealth_login_finish(cb)
        self.assertTrue(r["ok"], r)
        self.assertTrue(H.HwHealthCloud(self.home).load())

    def test_sync_without_login_returns_need_login(self):
        r = A.hwhealth_sync(30)
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("need_login"))

    def test_data_source_has_key_even_without_login(self):
        src = A.data_source()
        self.assertIn("huawei_health", src)
        self.assertFalse(src["huawei_health"])


if __name__ == "__main__":
    unittest.main()
