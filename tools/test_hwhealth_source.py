"""华为 Health Kit（官方 REST）离线回归：不联网、不用真实账号。

覆盖四件事：
  1. OAuth 授权 URL 的参数与 scope
  2. code / refresh 换 token 的请求体与落盘
  3. ActivityRecord → activities 行的字段、单位、类型
  4. 分页、去重、空数据与未配置时的明确报错
"""
import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from garmin_cn import hwhealth as H
from garmin_cn.store import Store

CFG = {
    "HW_HEALTH_CLIENT_ID": "test-client",
    "HW_HEALTH_CLIENT_SECRET": "test-secret",
    "HW_HEALTH_REDIRECT_URI": "https://runnercoach.cn/app/huawei/callback",
}


def ms(y, mo, d, h=8, mi=0, s=0):
    return int(dt.datetime(y, mo, d, h, mi, s).timestamp() * 1000)


def record(**over):
    a = {
        "id": "1592905552721",
        "desc": "running",
        "startTime": 1592905552721,
        "endTime": 1592906207222,
        "modifyTime": 1599290412916,
        "activityType": 56,
        "activeTime": 654501,
        "timeZone": "+0800",
        "activitySummary": {
            "paceSummary": {"avgPace": 831.1475, "bestPace": 0},
            "dataSummary": [
                {"dataTypeName": "com.huawei.continuous.steps.total",
                 "value": [{"fieldName": "steps", "integerValue": 949}]},
                {"dataTypeName": "com.huawei.continuous.distance.total",
                 "value": [{"fieldName": "distance", "floatValue": 610}]},
                {"dataTypeName": "com.huawei.continuous.calories.burnt.total",
                 "value": [{"fieldName": "calories_total", "floatValue": 66}]},
                {"dataTypeName": "com.huawei.continuous.exercise_heart_rate.statistics",
                 "value": [{"fieldName": "avg", "floatValue": 131},
                           {"fieldName": "max", "floatValue": 169},
                           {"fieldName": "min", "floatValue": 73}]},
            ],
        },
    }
    a.update(over)
    return a


class ConfigTest(unittest.TestCase):
    def tearDown(self):
        for k in list(CFG) + ["HW_HEALTH_SCOPES"]:
            os.environ.pop(k, None)

    def test_missing_config_raises_before_network(self):
        self.assertFalse(H.configured())
        with self.assertRaises(H.HwHealthError):
            H.login_url("s")

    def test_authorize_url(self):
        os.environ.update(CFG)
        q = parse_qs(urlsplit(H.login_url("state + /")).query)
        self.assertEqual(q["client_id"], ["test-client"])
        self.assertEqual(q["redirect_uri"], [CFG["HW_HEALTH_REDIRECT_URI"]])
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(set(q["scope"][0].split()), set(H.SCOPES))
        self.assertIn("activityrecord.read", q["scope"][0])
        # 默认只请求概要。详情没批下来却带上，华为回 1001502014，整条授权失败。
        self.assertNotIn("activity.read", q["scope"][0])
        # 位置明细个人开发者拿不到，不能偷偷带上
        self.assertNotIn("location.read", q["scope"][0])
        self.assertEqual(q["state"], ["state + /"])

    def test_scopes_env_override(self):
        os.environ.update(CFG)
        os.environ["HW_HEALTH_SCOPES"] = "activityrecord.read, activity.read"
        q = parse_qs(urlsplit(H.login_url("s")).query)
        self.assertEqual(set(q["scope"][0].split()),
                         {H.SCOPE_SUMMARY, H.SCOPE_DETAIL})

    def test_scopes_env_ignores_junk(self):
        os.environ.update(CFG)
        os.environ["HW_HEALTH_SCOPES"] = " , ,"
        self.assertEqual(H.scopes(), H.SCOPES)


class TokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        os.environ.update(CFG)
        self.cloud = H.HwHealthCloud(self.home)

    def tearDown(self):
        self.tmp.cleanup()
        for k in CFG:
            os.environ.pop(k, None)

    def test_exchange_sends_form_and_saves(self):
        with patch.object(H, "_http_form", return_value={
                "access_token": "at", "refresh_token": "rt",
                "expires_in": 3600, "scope": " ".join(H.SCOPES)}) as http:
            self.cloud.exchange("code-1")
            body = http.call_args.args[1]
            self.assertEqual(body["grant_type"], "authorization_code")
            self.assertEqual(body["code"], "code-1")
            self.assertEqual(body["client_id"], "test-client")
            self.assertEqual(body["client_secret"], "test-secret")
            self.assertEqual(body["redirect_uri"], CFG["HW_HEALTH_REDIRECT_URI"])
        self.assertTrue(self.cloud.auth_path.exists())
        self.assertEqual(self.cloud.access_token, "at")
        self.assertEqual(self.cloud.refresh_token, "rt")
        if os.name != "nt":
            mode = self.cloud.auth_path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_refresh_keeps_old_refresh_token_when_absent(self):
        self.cloud.refresh_token = "old-rt"
        with patch.object(H, "_http_form", return_value={
                "access_token": "new-at", "expires_in": 3600}) as http:
            self.cloud.refresh()
            self.assertEqual(http.call_args.args[1]["grant_type"], "refresh_token")
            self.assertEqual(http.call_args.args[1]["refresh_token"], "old-rt")
        self.assertEqual(self.cloud.access_token, "new-at")
        self.assertEqual(self.cloud.refresh_token, "old-rt")

    def test_auth_error_is_explicit(self):
        with patch.object(H, "_http_form", return_value={
                "error": "invalid_grant", "error_description": "bad code"}):
            with self.assertRaises(H.HwHealthAuthError) as err:
                self.cloud.exchange("bad")
            self.assertIn("bad code", str(err.exception))

    def test_status_does_not_leak_secret(self):
        self.cloud.access_token = "at"
        self.cloud.expires_at = time.time() + 3600
        self.cloud.save()
        st = H.status(self.home)
        self.assertTrue(st["logged_in"])
        self.assertNotIn("test-secret", json.dumps(st))
        self.assertNotIn("at", json.dumps(st))


class NormalizeTest(unittest.TestCase):
    def test_running_record(self):
        r = H.normalize(record())
        self.assertEqual(r["activity_id"], "1592905552721")
        self.assertEqual(r["type"], "run")
        self.assertEqual(r["distance_m"], 610)
        self.assertEqual(r["calories"], 66)
        self.assertEqual(r["avg_hr"], 131)
        self.assertEqual(r["max_hr"], 169)
        self.assertEqual(r["pace_s_km"], 831.1475)
        self.assertEqual(r["source"], "huawei_health")
        self.assertRegex(r["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(r["start_ts"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_types(self):
        self.assertEqual(H.normalize(record(activityType=13, desc="cycling"))["type"], "bike")
        self.assertEqual(H.normalize(record(activityType=90, desc="walking"))["type"], "walk")
        self.assertEqual(H.normalize(record(activityType=78, desc="strength"))["type"], "strength")
        # 类型号不认识时看 desc
        self.assertEqual(H.normalize(record(activityType=999, desc="outdoor run"))["type"], "run")

    def test_bad_records_skipped(self):
        self.assertIsNone(H.normalize({}))
        self.assertIsNone(H.normalize(record(id="")))
        self.assertIsNone(H.normalize(record(endTime=1)))

    def test_to_rows_dedup_and_sort(self):
        a = record(id="b", startTime=ms(2026, 12, 2), endTime=ms(2026, 12, 2, 9))
        b = record(id="a", startTime=ms(2026, 12, 1), endTime=ms(2026, 12, 1, 9))
        rows = H.to_rows([a, b, a])
        self.assertEqual([r["activity_id"] for r in rows], ["a", "b"])

    def test_missing_fields_are_none(self):
        a = record(activitySummary={})
        r = H.normalize(a)
        self.assertIsNone(r["distance_m"])
        self.assertIsNone(r["avg_hr"])
        self.assertIsNone(r["pace_s_km"])


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        os.environ.update(CFG)
        self.cloud = H.HwHealthCloud(self.home)
        self.cloud.access_token = "at"
        self.cloud.expires_at = time.time() + 3600
        self.cloud.save()

    def tearDown(self):
        self.tmp.cleanup()
        for k in CFG:
            os.environ.pop(k, None)

    def test_headers_and_time_window(self):
        with patch.object(H, "_http_json", return_value={"activityRecord": []}) as http:
            self.cloud.activities(1000, 2000)
            url = http.call_args.args[0]
            headers = http.call_args.args[1]
            q = parse_qs(urlsplit(url).query)
            self.assertEqual(q["startTime"], ["1000"])
            self.assertEqual(q["endTime"], ["2000"])
            self.assertEqual(headers["Authorization"], "Bearer at")
            self.assertEqual(headers["x-client-id"], "test-client")

    def test_pagination_follows_cursor_and_dedupes(self):
        pages = [
            {"activityRecord": [record(id="1")], "hasMoreData": True, "cursor": "c1"},
            {"activityRecord": [record(id="1"), record(id="2")], "hasMoreData": False},
        ]
        with patch.object(H, "_http_json", side_effect=pages) as http:
            rows = self.cloud.activities(1000, 2000)
            self.assertEqual([r["id"] for r in rows], ["1", "2"])
            self.assertEqual(http.call_count, 2)
            self.assertIn("cursor=c1", http.call_args_list[1].args[0])

    def test_401_becomes_auth_error(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 401, "unauthorized", {}, None)
        with patch.object(H.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(H.HwHealthAuthError):
                self.cloud.activities(1000, 2000)

    def test_sync_persists_rows(self):
        now = int(time.time() * 1000)
        a = record(id="now-1", startTime=now - 3600_000, endTime=now - 3000_000)
        with patch.object(H, "_http_json", return_value={"activityRecord": [a]}):
            store = Store(self.home / "data" / "data.db")
            n, rows = H.sync(store, self.home, days=1)
            self.assertEqual(n, 1)
            self.assertEqual(rows[0]["activity_id"], "now-1")
            got = store.conn.execute(
                "SELECT source,type FROM activities WHERE activity_id=?",
                ("now-1",)).fetchone()
            self.assertEqual(got["source"], "huawei_health")
            self.assertEqual(got["type"], "run")
            store.conn.close()

    def test_sync_without_login_is_explicit(self):
        H.HwHealthCloud(self.home).clear()
        store = Store(self.home / "data" / "data.db")
        with self.assertRaises(H.HwHealthAuthError):
            H.sync(store, self.home)
        store.conn.close()


if __name__ == "__main__":
    unittest.main()
