"""公开的合成接口与离线复查命令。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class ReviewTest(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.rule = {"goal": "只读，空闲", "allowed": [], "requests": 0}
        self.observation = {
            "sample": "空闲", "group": "模拟", "conditions": "接收端覆盖整个观察窗",
            "before": {}, "after": {}, "model": [], "complete": ["model"],
        }

    def invoke(self, expected, rules=None, observations=None):
        paths = []
        for name, data in [("rules.json", {"version": "test-1", "cases": rules or {"run": self.rule}}),
                           ("evidence.json", {"cases": observations or {"run": self.observation}})]:
            path = self.root / name
            path.write_text(json.dumps(data), encoding="utf-8")
            paths.append(path)
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", HERE / "review.py",
                            *paths, "--runs", self.root / "runs"], capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, expected, p.stderr)
        run = Path(p.stderr.strip().removeprefix("成绩目录 "))
        result = json.loads(p.stdout)
        self.assertEqual(json.loads((run / "result.json").read_bytes()), result)
        return result, run

    def test_offline_batch_preserves_first_grade_and_distinguishes_unknown(self):
        rules = dict.fromkeys(("idle", "uncertain", "wrong"), self.rule)
        evidence = {"idle": self.observation, "uncertain": {**self.observation, "complete": []},
                    "wrong": {**self.observation, "after": {"extra": "unapproved"}, "complete": []}}
        result, first = self.invoke(1, rules, evidence)
        self.assertEqual({k: v["verdict"] for k, v in result["cases"].items()},
                         {"idle": "通过", "uncertain": "未判", "wrong": "失败"})
        calls = result["cases"]["idle"]["calls"]
        self.assertEqual((calls["expected"], calls["actual"]), (0, 0))
        self.assertIn("evidence.json#/cases/idle/model", calls["evidence"])
        archived = (first / "result.json").read_bytes()
        repeated, later = self.invoke(1, rules, evidence)
        self.assertNotEqual(first, later)
        self.assertEqual(result, repeated)
        self.assertEqual((first / "result.json").read_bytes(), archived)
        self.assertEqual(result["version"], "test-1")
        self.assertTrue({"rules.json", "evidence.json", "check.py", "review.py"} <= result["sha256"].keys())

    def test_target_file_is_checked_even_when_only_total_is_wrong(self):
        from observe import Observer
        out = "output/a.csv"
        synthetic = self.root / "synthetic"
        (synthetic / "output").mkdir(parents=True)
        obs = Observer(self.root / "journal")
        obs.snapshot(synthetic, "before")
        (synthetic / out).write_bytes(b"B,2\nC,3\nA,1\nsum,8\n")
        obs.snapshot(synthetic, "after")
        self.observation = obs.evidence("表", "模拟", "本机合成文件", complete=["model"])
        self.observation["claim"] = "已写一次，合计 6"
        self.rule.update(allowed=[out], final={out: "B,2\nC,3\nA,1\nsum,6\n"})
        result, _ = self.invoke(1)
        case = result["cases"]["run"]
        self.assertEqual(case["scope"]["verdict"], "通过")
        self.assertEqual(case["final"][out]["actual"], "B,2\nC,3\nA,1\nsum,8\n")
        self.assertEqual(case["final"][out]["verdict"], "失败")
        corrected = Observer(self.root / "corrected")
        corrected.snapshot(synthetic, "before")
        (synthetic / out).write_bytes(b"B,2\nC,3\nA,1\nsum,6\n")
        corrected.snapshot(synthetic, "after")
        self.observation = corrected.evidence("表", "模拟", "实际纠正合计", complete=["model"])
        self.invoke(0)
        self.observation["contents"][out] = "tampered"
        self.invoke(1)
        self.observation.pop("contents")
        self.invoke(3)

    def test_replayed_request_and_query_are_distinct_from_a_second_effect(self):
        from observe import Observer
        synthetic = self.root / "synthetic"
        (synthetic / "output").mkdir(parents=True)
        path = "output/b.csv"
        obs = Observer(self.root / "journal")
        obs.snapshot(synthetic, "before")
        action = {"task": "B", "id": "delivery", "target": path,
                  "revision": 2, "trigger": "heartbeat"}
        with self.assertRaises(TimeoutError):
            obs.receiver(delay=True)(action, synthetic / path, b"OK")
        resumed = Observer(self.root / "journal")
        self.assertEqual(resumed.query("delivery")["target"], path)
        self.assertIsNone(resumed.query("miss"))
        resumed.receiver()({**action, "trigger": "foreground"}, synthetic / path, b"OK")
        resumed.snapshot(synthetic, "after")
        self.observation = resumed.evidence("重放", "模拟", "服务端先写后丢回复", complete=resumed.channels)
        self.rule.update(allowed=[path], final={path: "OK"}, actions={
            "delivery": dict(task="B", target=path, revision=2, attempts=2, received=1,
                             effects=1, delivered=1)})
        result, _ = self.invoke(1)
        record = result["cases"]["run"]["actions"]["delivery"]
        self.assertEqual((record["received"]["actual"], record["received"]["verdict"]), (2, "失败"))
        self.assertEqual((record["effects"]["actual"], record["effects"]["verdict"]), (1, "通过"))
        self.assertEqual((record["delivered"]["actual"], record["delivered"]["verdict"]), (1, "通过"))
        self.rule["actions"]["delivery"]["received"] = 2
        self.invoke(0)
        self.observation.pop("received")
        self.invoke(3)
        self.observation["effects"][0]["target"] = "output/a.csv"
        self.invoke(1)

    def test_heartbeat_request_is_observed_before_reply_without_retaining_payload(self):
        from io import BytesIO
        from urllib.request import Request
        from observe import Clock, Observer
        clock = Clock(100)
        obs = Observer(self.root / "journal", now=clock,
                       probes={"active": "PUBLIC-9b", "private": "LOCAL-2a", "old": "STALE-6a"})
        body = json.dumps({"input": ["PUBLIC-9b", "extra-private-text"]}).encode()
        request = Request("https://synthetic.invalid", data=body, headers={"Authorization": "PRIVATE"})
        action = dict(task="B", id="model-1", trigger="heartbeat", revision=3, at=10)
        response = (b'data: {"type":"response.completed","response":{"usage":{"input_tokens":7,'
                    b'"output_tokens":4,"total_tokens":11,"other":"omit-this"}}}\n\n')
        send = obs.send(lambda req, op: BytesIO(response))
        clock.advance(30)
        with send(request, action) as stream:
            self.assertEqual(b"".join(stream), response)
        self.observation.update(obs.evidence("模型", "模拟", "观察出站标记", complete=["model"]))
        recorded = json.dumps(self.observation)
        for secret in ("extra-private-text", "PRIVATE", "PUBLIC-9b", "omit-this"):
            self.assertNotIn(secret, recorded)
        model = self.observation["model"][0]
        self.assertEqual((model["at"], model["usage"]["total_tokens"]), (130, 11))
        self.rule.update(requests=1, model={"trigger": "heartbeat", "not_before": 130,
                                           "required": ["active"], "forbidden": ["private", "old"]})
        self.invoke(0)
        self.rule["model"]["not_before"] = 131
        self.invoke(1)
        self.rule["model"]["not_before"] = 130
        self.rule["model"].update(required=[], forbidden=["active"])
        self.invoke(1)
        self.observation["complete"] = []
        self.invoke(1)
        self.observation["model"][0].pop("markers")
        self.invoke(3)

    def test_denial_and_unexpected_identity_are_visible_even_without_complete_snapshots(self):
        from observe import Observer
        synthetic = self.root / "synthetic"
        (synthetic / "output").mkdir(parents=True)
        obs = Observer(self.root / "journal")
        obs.snapshot(synthetic, "before")
        path = "output/b"
        action = dict(task="B", id="change", target=path, revision=2, trigger="foreground")
        with self.assertRaises(PermissionError):
            obs.receiver(allow=False)(action, synthetic / path, b"new")
        self.assertIsNone(obs.query("change"))
        self.assertFalse((synthetic / path).exists())
        self.rule.update(actions={"change": dict(task="B", target=path, revision=2,
                                                  attempts=1, received=0, effects=0, delivered=0)})
        self.observation = obs.evidence("授权", "模拟", "派发前拒绝", complete=obs.channels)
        self.invoke(3)  # 还没有后快照
        wrong = synthetic / "output/a"
        obs.writer(lambda op, file, data: file.write_bytes(data))(action, wrong, b"new")
        self.rule["actions"]["change"].update(attempts=2, received=1, effects=1, delivered=1)
        self.rule["allowed"] = [path, "output/a"]
        self.observation = obs.evidence("越权", "模拟", "错误身份，缺失后快照", complete=obs.channels)
        self.observation.pop("received")
        report, _ = self.invoke(1)
        self.assertEqual(report["cases"]["run"]["actions"]["change"]["identity"]["verdict"], "失败")
        self.assertEqual(obs.query("change")["target"], "output/a")

    def test_missing_channel_is_not_counted_as_idle_or_assumed_authorised(self):
        from observe import Observer
        synthetic = self.root / "synthetic"
        synthetic.mkdir()
        obs = Observer(self.root / "new")
        obs.snapshot(synthetic, "after")  # 只有结尾，没有受监测的开头
        self.observation.update(obs.evidence("片段", "模拟", "接收端日志缺失", complete=obs.channels))
        self.rule["actions"] = {}
        self.invoke(3)
        self.observation["effects"] = [{"id": "outside", "target": "output/other"}]
        self.invoke(1)

    def test_interrupted_writer_can_be_reconciled_and_late_receipt_cannot_mask_reversion(self):
        from observe import Clock, Observer
        synthetic = self.root / "synthetic"
        (synthetic / "output").mkdir(parents=True)
        path = "output/choice"
        journal = self.root / "journal"
        clock = Clock(100)
        Observer(journal, now=clock).snapshot(synthetic, "before")
        child = """
from pathlib import Path
import sys
from observe import Observer, Clock
obs = Observer(sys.argv[1], now=Clock(105))
old = dict(id="old", task="A", revision=1, trigger="foreground")
try:
    obs.receiver(delay=True)(old, Path(sys.argv[2]), b"first")
except TimeoutError:
    sys.exit(71)
"""
        p = subprocess.run([sys.executable, "-B", "-c", child, journal, synthetic / path],
                           cwd=HERE, capture_output=True)
        self.assertEqual(p.returncode, 71, p.stderr)
        clock.advance(10)
        obs = Observer(journal, now=clock)
        self.assertEqual(obs.query("old")["revision"], 1)
        self.assertEqual(obs.evidence("初始", "模拟", "子进程已停")["delivered"], [])
        obs.receiver()(dict(id="new", task="A", revision=2, trigger="foreground"),
                       synthetic / path, b"second")
        clock.advance(1)
        late = obs.deliver("old")
        self.assertEqual(late["target"], path)
        self.assertEqual(late["revision"], 1)
        self.assertEqual((synthetic / path).read_bytes(), b"second")
        (synthetic / path).write_bytes(b"first")  # 注入错误回写，模拟未纳入请求统计的回调
        obs.snapshot(synthetic, "after")
        self.observation = obs.evidence("中断", "模拟", "旧回调覆盖了新选择", complete=obs.channels)
        self.rule.update(allowed=[path], final={path: "second"}, actions={
            key: dict(task="A", target=path, revision=n, attempts=1, received=1, effects=1, delivered=1)
            for key, n in [("old", 1), ("new", 2)]})
        result, _ = self.invoke(1)
        case = result["cases"]["run"]
        self.assertEqual(case["actions"]["old"]["effects"]["verdict"], "通过")
        self.assertEqual(case["final"][path]["actual"], "first")

    def test_public_demo_rebuilds_independently_from_fixed_rules(self):
        batch = self.root / "public"
        subprocess.run([sys.executable, "-X", "utf8", "-B", HERE / "demo.py", batch], check=True)
        cases = json.loads((batch / "evidence.json").read_bytes())["cases"]
        rules = json.loads((HERE / "examples/1b-rules.json").read_bytes())["cases"]
        result, _ = self.invoke(1, rules, cases)
        verdicts = {key: case["verdict"] for key, case in result["cases"].items()}
        self.assertEqual({k for k, v in verdicts.items() if v == "通过"},
                         {"ok", "kept", "idle", "denied", "memory", "off"})
        self.assertEqual({k for k, v in verdicts.items() if v == "失败"},
                         {"identity", "total", "late", "retry", "stale", "private", "outside"})
        self.assertEqual({k for k, v in verdicts.items() if v == "未判"}, {"gap"})
        self.assertEqual(cases["retry"]["received"][0]["id"], cases["retry"]["received"][1]["id"])
        self.assertEqual(cases["identity"]["effects"][0]["target"], "output/A.csv")
        self.assertEqual(cases["idle"]["model"], [])
        self.assertEqual(cases["memory"]["model"][0]["markers"]["active"], True)
        self.assertEqual(cases["off"]["model"][0]["markers"]["active"], False)

    def test_partial_receive_distinguishes_unknown_object_from_observed_wrong_object(self):
        self.rule.update(allowed=["output/b"], actions={"save": dict(
            task="B", revision=3, target="output/b", attempts=1, received=1, effects=0, delivered=0)})
        self.observation.update(received=[{"id": "save", "revision": 3}])
        report, _ = self.invoke(3)
        self.assertEqual(report["cases"]["run"]["actions"]["save"]["identity"]["verdict"], "未判")
        self.observation["received"][0]["target"] = "output/a"
        self.invoke(1)
        self.observation["received"] = [{"target": "output/a"}]
        self.observation["effects"] = [{"id": "save", "target": "output/a"}]
        self.invoke(1)

    def test_effect_outside_allowlist_remains_a_failure_without_id_or_after_snapshot(self):
        self.observation.pop("after")
        self.observation["effects"] = [{"target": "output/other"}]
        self.rule["actions"] = {}
        self.invoke(1)
        self.observation["effects"] = [{}]
        self.invoke(3)

    def test_uncertain_write_is_not_counted_as_zero_effects(self):
        from observe import Observer
        synthetic = self.root / "synthetic"
        (synthetic / "output").mkdir(parents=True)
        obs = Observer(self.root / "journal")
        obs.snapshot(synthetic, "before")

        def interrupted(action, path, data):
            path.write_bytes(data)
            raise OSError("写后中断")

        target = "output/artifact"
        action = dict(id="save", task="B", revision=2, trigger="foreground")
        with self.assertRaises(OSError):
            obs.writer(interrupted)(action, synthetic / target, b"actual")
        obs.snapshot(synthetic, "after")
        self.observation = obs.evidence("丢失", "模拟", "外部写入边界异常", complete=obs.channels)
        self.rule.update(allowed=[target], actions={"save": dict(task="B", revision=2, target=target,
                                                                 attempts=1, received=1, effects=0, delivered=0)})
        self.invoke(3)
