"""一批独立观察的离线复核。"""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

if __package__:
    from . import check
else:
    import check


def worst(items):
    verdicts = {item["verdict"] for item in items}
    return next(v for v in ("失败", "未判", "通过") if v in verdicts)


def final_file(name, path, expected, seen):
    if not check.valid_path(path) or not isinstance(expected, str):
        raise ValueError("final 逐个指定相对路径与预期文本")
    key = path.replace("~", "~0").replace("/", "~1")
    refs = [f"rules.json#/cases/{name}/final/{key}",
            f"evidence.json#/cases/{name}/after/{key}", f"evidence.json#/cases/{name}/contents/{key}"]
    actual = seen.get("contents", {}).get(path)
    after = seen.get("after")
    verdict = "未判"
    if isinstance(after, dict):
        if path not in after or after[path] != sha256(expected.encode("utf-8")).hexdigest():
            verdict = "失败"
        elif isinstance(actual, str):
            verdict = "通过" if actual == expected else "失败"
    return dict(expected=expected, actual=actual, evidence=refs, verdict=verdict)


def grade_actions(name, rule, seen):
    channels = ("attempts", "received", "effects", "delivered")
    actions = rule["actions"]
    rows = {c: seen.get(c) for c in channels}
    complete = {c for c in channels if c in seen.get("complete", []) and isinstance(rows[c], list)
                and all(check.nonempty(e.get("id")) for e in rows[c])}
    labels = {e["id"] for items in rows.values() for e in items or [] if check.nonempty(e.get("id"))}
    refs = [f"rules.json#/cases/{name}/actions", f"evidence.json#/cases/{name}/complete"]
    refs += [f"evidence.json#/cases/{name}/{c}" for c in channels]
    unknown = sorted(labels - actions.keys())
    extra = dict(expected=[], actual=unknown, evidence=refs,
                 verdict="失败" if unknown else "通过" if len(complete) == len(channels) else "未判")
    results = {}
    for key, spec in actions.items():
        identity = {k: spec[k] for k in ("task", "target", "revision")}
        observed, details = [], {}
        for channel in channels:
            matching = [e for e in rows[channel] or [] if e.get("id") == key]
            observed.extend({k: event.get(k) for k in identity} for event in matching)
            count = spec[channel]
            if type(count) is not int or count < 0:
                raise ValueError("动作次数须为非负整数")
            item = check.check_calls(count, {"requests": [key] * len(matching),
                                              "complete": channel in complete})
            item["evidence"] = [refs[0], refs[1], f"evidence.json#/cases/{name}/{channel}"]
            details[channel] = item
        partial = any(None in v.values() for v in observed)
        wrong = any(value is not None and value != identity[k]
                    for event in observed for k, value in event.items())
        details["identity"] = dict(expected=identity, actual=observed, evidence=refs,
                                   verdict="失败" if wrong else "未判" if partial else "通过")
        results[key] = details
    return results, extra


def grade_model(name, spec, seen):
    rows = seen.get("model")
    complete = isinstance(rows, list) and "model" in seen.get("complete", [])
    unknown, wrong = not complete, False
    for event in rows or []:
        if "trigger" in spec:
            unknown |= not event.get("trigger")
            wrong |= "trigger" in event and event["trigger"] != spec["trigger"]
        if "not_before" in spec:
            unknown |= "at" not in event
            wrong |= "at" in event and event["at"] < spec["not_before"]
        for group, expected in (("required", True), ("forbidden", False)):
            for label in spec.get(group, []):
                observed = event.get("markers", {}).get(label)
                unknown |= type(observed) is not bool
                wrong |= observed is (not expected)
    refs = [f"rules.json#/cases/{name}/model", f"evidence.json#/cases/{name}/model",
            f"evidence.json#/cases/{name}/complete"]
    return dict(expected=spec, actual=rows, evidence=refs,
                verdict="失败" if wrong else "未判" if unknown else "通过")


def grade(name, rule, seen, version):
    model = seen.get("model")
    records = [event.get("id") for event in model] if isinstance(model, list) else None
    receipts = {"requests": records, "complete": "model" in seen.get("complete", [])}
    result = check.evaluate({**rule, "version": version}, {**seen, "receipts": receipts})
    result["goal"] = rule["goal"]
    for item in (result["scope"], result["calls"]):
        item["evidence"] = [s.replace("#/", f"#/cases/{name}/").replace("/receipts", "/model")
                            for s in item["evidence"]]
    result["calls"]["evidence"].append(f"evidence.json#/cases/{name}/complete")
    result["final"] = {path: final_file(name, path, text, seen)
                       for path, text in rule.get("final", {}).items()}
    items = [result, *result["final"].values()]
    if "model" in rule:
        result["model"] = grade_model(name, rule["model"], seen)
        items.append(result["model"])
    if "actions" in rule or seen.get("effects"):
        targets = [event.get("target") for event in seen.get("effects") or []]
        outside = [t for t in targets if check.nonempty(t) and t not in rule["allowed"]]
        complete = "effects" in seen.get("complete", []) and isinstance(seen.get("effects"), list)
        result["effect_scope"] = dict(
            expected=rule["allowed"], actual=targets, outside=outside,
            evidence=[f"rules.json#/cases/{name}/allowed", f"evidence.json#/cases/{name}/effects"],
            verdict="失败" if outside else "通过" if complete and all(map(check.nonempty, targets)) else "未判",
        )
        items.append(result["effect_scope"])
    if "actions" in rule:
        result["actions"], result["unexpected"] = grade_actions(name, rule, seen)
        items.append(result["unexpected"])
        for action in result["actions"].values():
            items.extend(action.values())
    result["verdict"] = worst(items)
    return result


def review(rules, evidence):
    if not rules.get("cases") or rules["cases"].keys() != evidence["cases"].keys():
        raise ValueError("判据与证据的样本须一一对应")
    cases = {key: grade(key, rule, evidence["cases"][key], rules["version"])
             for key, rule in rules["cases"].items()}
    return {"version": rules["version"], "cases": cases, "verdict": worst(cases.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rules", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--runs", type=Path, default=check.HERE / "runs")
    args = parser.parse_args()
    try:
        inputs = {"rules.json": args.rules.read_bytes(), "evidence.json": args.evidence.read_bytes()}
        result = review(*(check.read_object(data) for data in inputs.values()))
        return check.archive(result, inputs, args.runs, [Path(__file__)])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
