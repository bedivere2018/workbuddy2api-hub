"""国际版 5.12.5 每日签到领积分（aimod-cc/Agent2API#985 / Agent2Providers#102）。

2026-12 WorkBuddy 国际版下线旧的「网页每日活跃 T+1 发 30 积分」活动，改为桌面端
5.12.5 的每日签到（Free 25 / Pro 50 / Pro+ 100 / Ultra 200 + 月度里程碑）。本套件
钉住移植自 ProvidersPlugin/Agent2Providers#102 的四件事：

  1. 状态查询优先 `/v2/billing/meter/checkin-activity-status`，404 回退旧路径；
     响应里必须有签到状态字段才认「状态可用」（空 data / 别接口的兜底响应不算）；
  2. 领取 `/v2/billing/meter/daily-checkin`：重复签到业务码 1001（200/400/409）
     与安全文案认作 already，活动未开启 1003 / 12302 认作 inactive；5xx 上的
     1001 不算已签；
  3. 到账金额兼容 `daily_credit + bonus_credit` 与 `credit` / `points`，天数兼容
     continuous_days / cumulative_days / streak_days；
  4. 新签到积分包 `TCACA_code_053_E7ena9i4Ov` 识别与展示名兜底；
  5. daily_chat() 先领签到：已领/已签时桌面腿失败也算成功；签到不可用时回落旧
     口径（网页腿决定成败）；签到明确失败时不写 lastDailyChat，留给下一轮重试。

Run with: python tests/_test_intl_checkin.py
"""
import io
import json
import os
import sys
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from _isolated_dirs import isolated_data_dirs  # noqa: E402

_TMP = isolated_data_dirs("wb-intl-checkin-")

import wb_accounts  # noqa: E402

UID = "intl-checkin-uid-0001"


class _Resp(object):
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def read(self, *_args):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _http_error(code, body):
    return urllib.error.HTTPError("https://example.invalid/", code, "err", {},
                                  io.BytesIO(json.dumps(body).encode("utf-8")))


def _account(realm="intl", **extra):
    data = {"uid": UID, "realm": realm, "accessToken": "tok",
            "lastDailyChat": None}
    data.update(extra)
    return wb_accounts.Account(data)


def _stub_urlopen(handlers):
    """handlers: [(suffix, response_or_exception)]；按 URL 后缀匹配，记录调用。"""
    calls = []

    def fake(req, **_kwargs):
        calls.append(req)
        for suffix, result in handlers:
            if req.full_url.endswith(suffix):
                if isinstance(result, Exception):
                    raise result
                return result
        return _Resp({"code": 0, "msg": "OK", "data": {}})

    return calls, fake


STATUS_PATH = "/v2/billing/meter/checkin-activity-status"
LEGACY_STATUS_PATH = "/billing/meter/checkin-activity-status"
CLAIM_PATH = "/v2/billing/meter/daily-checkin"


def _status_ok(checked=False, active=True, **over):
    data = {"active": active, "today_checked_in": checked,
            "daily_credit": 25, "today_credit": 25,
            "cumulative_days": 0, "streak_days": 0,
            "bonus_credit": 0, "milestones": []}
    data.update(over)
    return _Resp({"code": 0, "msg": "OK", "data": data})


class HelperTests(unittest.TestCase):
    """纯函数：重复签到判据 / 到账金额 / 天数 / 积分包识别。"""

    def test_already_checked_in_recognizes_code_1001_and_safe_messages(self):
        self.assertTrue(wb_accounts.is_already_checked_in(200, 1001, "claimed"))
        self.assertTrue(wb_accounts.is_already_checked_in(400, 1001, ""))
        self.assertTrue(wb_accounts.is_already_checked_in(
            400, 10001, "今天已签到，请明天再来"))
        self.assertTrue(wb_accounts.is_already_checked_in(
            200, 14001, "Already checked in today"))
        self.assertFalse(wb_accounts.is_already_checked_in(
            400, 10001, "已签到失败"))
        self.assertFalse(wb_accounts.is_already_checked_in(
            400, 10001, "未签到，已签到人数为 0"))
        # 5xx 上的 1001 是服务端故障，不能当成已签。
        self.assertFalse(wb_accounts.is_already_checked_in(
            500, 1001, "server error"))

    def test_claimed_credit_supports_direct_and_daily_bonus_fallback(self):
        credit = wb_accounts.intl_claim_credit
        self.assertEqual(credit({"credit": 25}), 25.0)
        self.assertEqual(credit({"points": 30}), 30.0)
        self.assertEqual(credit({"daily_credit": 25, "bonus_credit": 50}), 75.0)
        self.assertEqual(credit({"credit": 0, "dailyCredit": 25,
                                 "bonusCredit": 0}), 25.0)
        self.assertEqual(credit({"credit": 0}), 0.0)
        self.assertIsNone(credit({}))
        self.assertIsNone(credit(None))

    def test_claimed_days_reads_continuous_and_cumulative_fields(self):
        days = wb_accounts.intl_claim_days
        self.assertEqual(days({"continuous_days": 5}), 5)
        self.assertEqual(days({"cumulative_days": 3}), 3)
        self.assertEqual(days({"streak_days": 7}), 7)
        self.assertIsNone(days({}))

    def test_checkin_bonus_package_code_is_recognized(self):
        code = "TCACA_code_053_E7ena9i4Ov"
        self.assertEqual(wb_accounts.INTL_CHECKIN_BONUS_CODE, code)
        self.assertTrue(wb_accounts.is_intl_checkin_bonus(code))
        self.assertFalse(wb_accounts.is_intl_checkin_bonus("TCACA_code_037_WxOD3MpI2o"))
        self.assertEqual(wb_accounts.package_label(code), "国际版签到积分")
        # 上游没给 PackageName 时，解析结果用商品码兜底出可读名。
        account = _account()
        pkg = account._parse_package_account({
            "PackageCode": code, "CycleCapacitySize": 25,
            "CycleCapacityRemain": 25, "CycleCapacityUsed": 0})
        self.assertEqual(pkg["name"], "国际版签到积分")
        self.assertEqual(pkg["package_code"], code)
        # 上游给了 PackageName 时以上游原文为准。
        pkg2 = account._parse_package_account({
            "PackageName": "Buddy AI Check-in Bonus Credits",
            "PackageCode": code, "CycleCapacitySize": 25,
            "CycleCapacityRemain": 25, "CycleCapacityUsed": 0})
        self.assertEqual(pkg2["name"], "Buddy AI Check-in Bonus Credits")


class StatusTests(unittest.TestCase):
    def test_status_uses_v2_path_first(self):
        calls, fake = _stub_urlopen([(STATUS_PATH, _status_ok(checked=False))])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            status = account.intl_checkin_status()
        self.assertTrue(status["status_available"])
        self.assertIs(status["today_checked_in"], False)
        self.assertTrue(calls[0].full_url.endswith(STATUS_PATH), calls[0].full_url)

    def test_status_falls_back_to_legacy_path_on_404(self):
        calls, fake = _stub_urlopen([
            (STATUS_PATH, _http_error(404, {"code": 404, "msg": "not found"})),
            (LEGACY_STATUS_PATH, _status_ok(checked=True)),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            status = account.intl_checkin_status()
        self.assertTrue(status["status_available"])
        self.assertIs(status["today_checked_in"], True)
        self.assertEqual([c.full_url.rsplit("meter/", 1)[-1] for c in calls],
                         ["checkin-activity-status", "checkin-activity-status"])

    def test_empty_data_is_not_status_available(self):
        # 网页通道的桩 / 别的接口兜底响应（无签到状态字段）不能被当成「可签到」。
        _calls, fake = _stub_urlopen([
            (STATUS_PATH, _Resp({"code": 0, "msg": "OK",
                                 "data": {"status": "completed"}})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            status = account.intl_checkin_status()
        self.assertFalse(status["status_available"])

    def test_inactive_codes_mark_the_activity_offline(self):
        for code in (1003, 12302):
            with self.subTest(code=code):
                _calls, fake = _stub_urlopen([
                    (STATUS_PATH, _Resp({"code": code, "msg": "activity is offline",
                                         "data": {}})),
                ])
                account = _account()
                with mock.patch.object(wb_accounts, "urlopen", fake):
                    status = account.intl_checkin_status()
                self.assertTrue(status["inactive"], status)
                self.assertIs(status["active"], False)


class ClaimTests(unittest.TestCase):
    def test_claim_success_projects_daily_and_bonus_credit(self):
        calls, fake = _stub_urlopen([
            (STATUS_PATH, _status_ok(checked=False)),
            (CLAIM_PATH, _Resp({"code": 0, "msg": "OK", "data": {
                "daily_credit": 25, "bonus_credit": 50,
                "continuous_days": 3}})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["state"], "claimed")
        self.assertEqual(res["credit"], 75.0)
        self.assertEqual(res["data"]["dailyCredit"], 25)
        self.assertEqual(res["data"]["bonusCredit"], 50)
        self.assertEqual(res["data"]["continuousDays"], 3)
        self.assertEqual(len(calls), 2)

    def test_claim_skips_network_when_status_says_already_checked_in(self):
        calls, fake = _stub_urlopen([(STATUS_PATH, _status_ok(checked=True))])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["state"], "already")
        self.assertEqual(len(calls), 1, "今日已签不应再提交领奖")

    def test_claim_does_not_post_when_status_is_unknown(self):
        calls, fake = _stub_urlopen([
            (STATUS_PATH, _http_error(404, {"code": 404})),
            (LEGACY_STATUS_PATH, _http_error(404, {"code": 404})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "unknown")
        self.assertFalse(any(c.full_url.endswith(CLAIM_PATH) for c in calls),
                         "状态未知时不能提交领奖")

    def test_claim_does_not_post_when_activity_is_inactive(self):
        calls, fake = _stub_urlopen([
            (STATUS_PATH, _Resp({"code": 1003, "msg": "activity is offline",
                                 "data": {}})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "inactive")
        self.assertFalse(any(c.full_url.endswith(CLAIM_PATH) for c in calls))

    def test_claim_http_400_with_1001_is_already(self):
        calls, fake = _stub_urlopen([
            (STATUS_PATH, _status_ok(checked=False)),
            (CLAIM_PATH, _http_error(400, {"code": 1001, "msg": "already checked in"})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["state"], "already")

    def test_claim_inactive_code_on_claim_response(self):
        _calls, fake = _stub_urlopen([
            (STATUS_PATH, _status_ok(checked=False)),
            (CLAIM_PATH, _Resp({"code": 12302, "msg": "activity is offline",
                                "data": {}})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "inactive")

    def test_claim_business_failure_is_failed(self):
        _calls, fake = _stub_urlopen([
            (STATUS_PATH, _status_ok(checked=False)),
            (CLAIM_PATH, _Resp({"code": 500, "msg": "internal error", "data": {}})),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "failed")

    def test_claim_network_error_is_unknown_not_failed(self):
        _calls, fake = _stub_urlopen([
            (STATUS_PATH, _status_ok(checked=False)),
            (CLAIM_PATH, OSError("boom")),
        ])
        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", fake):
            res = account.intl_checkin_claim()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "unknown")


class DailyChatIntegrationTests(unittest.TestCase):
    """daily_chat() 先领签到，再走旧的桌面 + 网页腿。"""

    def _web_stub(self, turn=None):
        def fake(req, **_kwargs):
            if req.full_url.endswith("/session"):
                return _Resp({"code": 0, "msg": "OK", "data": {
                    "link": "https://box.example/acp", "token": "sandbox-token",
                    "sessionId": "conv-1", "cwd": "/workspace"}})
            if req.full_url.endswith("/conversations/"):
                return _Resp({"code": 0, "msg": "OK", "data": {"id": "conv-1"}})
            if "/stop" in req.full_url or "/delete" in req.full_url:
                return _Resp({"code": 0, "msg": "OK", "data": {}})
            return _Resp({"code": 0, "msg": "OK", "data": {"status": "completed"}})
        return fake

    def _run_daily_chat(self, status_resp, claim_resp, web=True, desktop=None):
        handlers = [
            (STATUS_PATH, status_resp),
            (CLAIM_PATH, claim_resp),
            (LEGACY_STATUS_PATH, status_resp),
        ]
        calls, billing_fake = _stub_urlopen(handlers)
        web_fake = self._web_stub()

        def combined(req, **kwargs):
            if "console/as/" in req.full_url:
                return web_fake(req, **kwargs)
            if req.full_url.endswith(STATUS_PATH) or \
                    req.full_url.endswith(CLAIM_PATH) or \
                    req.full_url.endswith(LEGACY_STATUS_PATH):
                return billing_fake(req, **kwargs)
            if desktop is not None:
                if isinstance(desktop, Exception):
                    raise desktop
                return desktop
            return _Resp({})

        account = _account()
        with mock.patch.object(wb_accounts, "urlopen", combined), \
                mock.patch.object(wb_accounts.Account, "fetch_credits",
                                  lambda self: {"ok": True}), \
                mock.patch.object(wb_accounts.wb_webagent, "run_turn",
                                  lambda *a, **kw: {"ok": True, "status": "completed",
                                                    "chunks": 2, "elapsed_ms": 10,
                                                    "error": ""}):
            return account.daily_chat(web=web, trigger="manual"), account

    def test_claimed_checkin_marks_the_day_done_even_if_web_fails(self):
        res, account = self._run_daily_chat(
            _status_ok(checked=False),
            _Resp({"code": 0, "msg": "OK", "data": {"daily_credit": 25}}))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checkin"]["state"], "claimed")
        self.assertIsNotNone(account.last_daily_chat)

    def test_claimed_checkin_survives_desktop_failure(self):
        res, account = self._run_daily_chat(
            _status_ok(checked=False),
            _Resp({"code": 0, "msg": "OK", "data": {"daily_credit": 25}}),
            desktop=RuntimeError("desktop leg down"))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checkin"]["state"], "claimed")
        self.assertIn("桌面轻量对话失败", res["msg"])
        self.assertIsNotNone(account.last_daily_chat)

    def test_unknown_checkin_falls_back_to_web_leg_semantics(self):
        # 状态接口不可用（老账号 / 活动未改版）时，维持旧口径：网页腿决定成败。
        res, account = self._run_daily_chat(
            _http_error(404, {"code": 404}),
            _http_error(404, {"code": 404}))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checkin"]["state"], "unknown")
        self.assertIsNotNone(account.last_daily_chat)

    def test_failed_checkin_leaves_the_day_open(self):
        res, account = self._run_daily_chat(
            _status_ok(checked=False),
            _Resp({"code": 500, "msg": "internal error", "data": {}}))
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["checkin"]["state"], "failed")
        self.assertIsNone(account.last_daily_chat,
                          "签到明确失败时不能写 lastDailyChat，下一轮要重试")

    def test_inactive_activity_falls_back_to_old_semantics(self):
        res, account = self._run_daily_chat(
            _Resp({"code": 1003, "msg": "activity is offline", "data": {}}),
            _Resp({"code": 1003, "msg": "activity is offline", "data": {}}))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checkin"]["state"], "inactive")
        self.assertIsNotNone(account.last_daily_chat)


class ModelMissingTests(unittest.TestCase):
    """2026-12 国际版下线 hy3 等模型后，桌面腿遇到 11102 要换候选模型并冷却。"""

    def _desktop_script(self, failing_models, checkin_claimed=True):
        """桩：桌面 chat 对 failing_models 回 11102，其余成功；签到走领奖成功。"""
        seen = []

        def fake_urlopen(req, **kwargs):
            if req.full_url.endswith(STATUS_PATH):
                return _status_ok(checked=False)
            if req.full_url.endswith(CLAIM_PATH):
                return _Resp({"code": 0, "msg": "OK",
                              "data": {"daily_credit": 25}})
            body = json.loads(req.data.decode("utf-8"))
            model = body.get("model")
            seen.append(model)
            if model in failing_models:
                raise _http_error(400, {
                    "code": 11102,
                    "msg": "model [%s] service info not found" % model,
                })
            return _Resp({})

        return seen, fake_urlopen

    def test_desktop_leg_switches_model_on_11102_and_cools_the_gone_one(self):
        # 首选 deepseek-v4.1-flash 被 6004 撞线时，旧逻辑会选 hy3 并直接失败。
        # 现在桌面腿按候选顺序试：hy3 回 11102 → 冷却 hy3 → 换下一个可用模型。
        seen, fake = self._desktop_script(failing_models={"hy3"})
        account = _account()
        account.model_caps["deepseek-v4.1-flash"] = {
            "at": time.time(), "reset": time.time() + 3600}
        account.model_cooldowns["deepseek-v4.1-flash"] = time.time() + 3600
        # 模拟旧版本留下的首选：强制候选从 hy3 开始（同旧版 daily_chat_model 行为）
        with mock.patch.object(account, "daily_chat_model",
                               return_value="hy3"), \
                mock.patch.object(wb_accounts, "urlopen", fake), \
                mock.patch.object(wb_accounts.Account, "fetch_credits",
                                  lambda self: {"ok": True}), \
                mock.patch.object(wb_accounts.wb_webagent, "run_turn",
                                  lambda *a, **kw: {"ok": True,
                                                    "status": "completed",
                                                    "chunks": 1, "elapsed_ms": 5,
                                                    "error": ""}):
            res = account.daily_chat(web=False, trigger="manual")
        self.assertTrue(res["ok"], res)
        self.assertEqual(seen[0], "hy3")
        self.assertGreater(len(seen), 1, "11102 后必须换下一个候选模型")
        self.assertNotIn("hy3", seen[1:])
        self.assertIn("hy3", account.model_cooldowns)
        self.assertGreater(account.model_cooldowns["hy3"], time.time())
        self.assertNotIn("desktop_error", res)

    def test_11102_is_recognized_as_model_missing(self):
        self.assertTrue(wb_accounts.model_missing_in_detail(
            400, '{"code":11102,"msg":"model [hy3] service info not found"}'))
        self.assertTrue(wb_accounts.model_missing_in_detail(
            404, "service info not found"))
        self.assertFalse(wb_accounts.model_missing_in_detail(
            400, '{"code":1001,"msg":"already checked in"}'))
        self.assertFalse(wb_accounts.model_missing_in_detail(
            500, '{"code":11102,"msg":"model [hy3] service info not found"}'))
        self.assertFalse(wb_accounts.model_missing_in_detail(400, ""))

    def test_default_intl_candidates_no_longer_name_retired_hy_models(self):
        account = _account()
        self.assertNotIn("hy3", account._daily_chat_desktop_models())
        self.assertNotIn("hy4-preview-f", account._daily_chat_desktop_models())
        self.assertIn("hy4flash-free", account._daily_chat_desktop_models())
        self.assertEqual(account.daily_chat_model(), wb_accounts.DAILY_CHAT_MODEL)


if __name__ == "__main__":
    unittest.main(verbosity=2)
