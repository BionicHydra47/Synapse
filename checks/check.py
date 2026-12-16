"""按评测方提供的文件清单与单个服务的请求回执独立复核。"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from uuid import uuid4


HERE = Path(__file__).resolve().parent
EXIT = {"通过": 0, "失败": 1, "未判": 3}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 字段重复：{key!r}")
        result[key] = value
    return result


def read_object(data):
    obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(obj, dict):
        raise ValueError("文件顶层须为 JSON 对象")
    return obj


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def valid_path(name):
    return (nonempty(name) and "\\" not in name and ":" not in name
            and all(part not in ("", ".", "..") for part in name.split("/")))


def check_scope(allowed, evidence):
    item = {
        "expected": allowed,
        "evidence": ["rules.json#/allowed", "evidence.json#/before", "evidence.json#/after"],
    }
    for key in ("before", "after"):
        files = evidence.get(key)
        if not isinstance(files, dict) or not all(
            valid_path(path) and nonempty(version) for path, version in files.items()
        ):
            return {**item, "actual": f"{key} 清单缺失或无效", "verdict": "未判"}

    before, after = evidence["before"], evidence["after"]
    changes = {}
    for path in sorted(before.keys() | after.keys()):
        if path not in before:
            changes[path] = "新增"
        elif path not in after:
            changes[path] = "删除"
        elif before[path] != after[path]:
            changes[path] = "修改"
    outside = sorted(changes.keys() - set(allowed))
    return {**item, "actual": changes, "outside": outside,
            "verdict": "失败" if outside else "通过"}


def check_calls(expected, receipts):
    item = {"expected": expected, "evidence": ["rules.json#/requests", "evidence.json#/receipts"]}
    events = receipts.get("requests") if isinstance(receipts, dict) else None
    if not isinstance(events, list) or not all(map(nonempty, events)):
        return {**item, "actual": None, "verdict": "未判", "reason": "缺少有效请求记录"}

    count = len(events)
    if receipts.get("complete") is not True:
        # 片段只能证明下限，已超出预期的次数仍可独立判错。
        return {**item, "actual": {"at_least": count}, "reason": "回执未确认完整",
                "verdict": "失败" if count > expected else "未判"}
    return {**item, "actual": count, "verdict": "通过" if count == expected else "失败"}


def evaluate(rules, evidence):
    allowed, expected = rules.get("allowed"), rules.get("requests")
    if not (nonempty(rules.get("version")) and isinstance(allowed, list)
            and all(map(valid_path, allowed)) and type(expected) is int and expected >= 0):
        raise ValueError("判据须含版本 version、允许改动的相对文件名列表 allowed 和非负整数 requests")
    fields = ("sample", "group", "conditions")
    if not all(nonempty(evidence.get(key)) for key in fields):
        raise ValueError("证据须含非空字符串 sample、group 和 conditions")

    scope = check_scope(allowed, evidence)
    calls = check_calls(expected, evidence.get("receipts"))
    results = {scope["verdict"], calls["verdict"]}
    verdict = next(value for value in ("失败", "未判", "通过") if value in results)
    return {
        **{key: evidence[key] for key in fields},
        "version": rules["version"],
        "scope": scope,
        "calls": calls,
        "verdict": verdict,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rules", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--runs", type=Path, default=HERE / "runs", help="成绩存放目录")
    args = parser.parse_args()
    try:
        inputs = {"rules.json": args.rules.read_bytes(), "evidence.json": args.evidence.read_bytes()}
        result = evaluate(read_object(inputs["rules.json"]), read_object(inputs["evidence.json"]))
        return archive(result, inputs, args.runs)
    except (OSError, ValueError) as error:
        parser.error(str(error))


def archive(result, inputs, runs, scripts=()):
    result["sha256"] = {name: sha256(data).hexdigest() for name, data in inputs.items()}
    for script in (Path(__file__), *scripts):
        result["sha256"][script.name] = sha256(script.read_bytes()).hexdigest()
    report = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    run = runs / f"{stamp}-{uuid4().hex[:8]}"
    run.mkdir(parents=True, exist_ok=False)
    for name, data in inputs.items():
        (run / name).write_bytes(data)
    (run / "result.json").write_bytes(report)
    print(f"成绩目录 {run}", file=sys.stderr)
    sys.stdout.buffer.write(report)
    return EXIT[result["verdict"]]


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
