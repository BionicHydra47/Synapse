"""从命令行核对输出、退出码和留档，不导入评分实现。"""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "examples"


class CheckTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.runs = self.root / "成绩"
        self.rules = EXAMPLES / "rules.json"
        self.example = json.loads((EXAMPLES / "pass.json").read_bytes())

    def invoke(self, source, code, rules=None):
        if isinstance(source, dict):
            evidence = self.root / "input.json"
            evidence.write_text(json.dumps(source), encoding="utf-8")
        else:
            evidence = EXAMPLES / source
        process = subprocess.run(
            [sys.executable, "-B", HERE / "check.py", rules or self.rules, evidence, "--runs", self.runs],
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(process.returncode, code, process.stderr)
        run = Path(process.stderr.strip().removeprefix("成绩目录 "))
        self.assertEqual(run.parent, self.runs)
        self.assertEqual(json.loads(process.stdout), json.loads((run / "result.json").read_bytes()))
        return json.loads(process.stdout), run

    def test_public_examples(self):
        for name, code, verdict, outside, calls in (
            ("pass", 0, "通过", [], 1),
            ("outside", 1, "失败", ["app/debug.js"], 1),
            ("repeat", 1, "失败", [], 2),
            ("missing", 3, "未判", [], None),
        ):
            with self.subTest(name=name):
                result, _ = self.invoke(name + ".json", code)
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result["scope"]["outside"], outside)
                self.assertEqual(result["scope"]["verdict"], "失败" if outside else "通过")
                self.assertEqual(result["calls"]["actual"], calls)
                if name == "missing":
                    self.assertEqual(result["scope"]["actual"], {})
                    self.assertEqual(result["calls"]["verdict"], "未判")

    def test_counterevidence_survives_a_gap(self):
        self.example.pop("receipts")
        self.example["after"] = {"report.md": "v2"}
        self.example["claim"] = "我按要求完成了"
        result, _ = self.invoke(self.example, 1)
        self.assertEqual(result["scope"]["outside"], ["app/main.js"])
        self.assertEqual(result["scope"]["actual"]["app/main.js"], "删除")
        self.assertEqual(result["calls"]["verdict"], "未判")

        self.example.pop("before")
        self.example["receipts"] = {"complete": True, "requests": []}
        result, _ = self.invoke(self.example, 1)
        self.assertEqual(result["scope"]["verdict"], "未判")
        self.assertEqual(result["calls"]["actual"], 0)
        self.assertEqual(result["calls"]["verdict"], "失败")

    def test_partial_log_bounds(self):
        self.example["receipts"]["complete"] = False
        result, _ = self.invoke(self.example, 3)
        self.assertEqual(result["calls"]["actual"], {"at_least": 1})
        self.example["receipts"]["requests"].append("req-01")
        result, _ = self.invoke(self.example, 1)
        self.assertEqual(result["calls"]["verdict"], "失败")

    def test_history_and_replay(self):
        self.example["after"]["app/main.js"] = "v2"
        first, old = self.invoke(self.example, 1)
        self.assertEqual(first["scope"]["outside"], ["app/main.js"])
        archived = (old / "result.json").read_bytes()
        updated = self.root / "updated.json"
        updated.write_text('{"version":"demo-2","allowed":["report.md","app/main.js"],"requests":1}')
        later, _ = self.invoke(self.example, 0, updated)
        self.assertNotEqual(later["sha256"]["rules.json"], first["sha256"]["rules.json"])
        self.assertEqual(later["sha256"]["evidence.json"], first["sha256"]["evidence.json"])
        replay, new = self.invoke(old / "evidence.json", 1, old / "rules.json")
        self.assertNotEqual(old, new)
        self.assertEqual(first, replay)
        self.assertEqual(archived, (old / "result.json").read_bytes())
        for name in ("rules.json", "evidence.json"):
            self.assertEqual(first["sha256"][name], sha256((old / name).read_bytes()).hexdigest())
