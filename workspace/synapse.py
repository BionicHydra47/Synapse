"""Synapse 1A. A local, human-readable sequence of decisions and observations."""
import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parent
TASKS = ROOT / "tasks"
STATES = {"active": "进行中", "paused": "暂停", "done": "完成", "stopped": "终止"}
RESULTS = {"verified": "已验证", "draft": "草稿", "unknown": "待核实", "blocked": "受阻"}
FIELDS = {"goal": "目标", "stage": "阶段约定", "scope": "授权与限制",
          "carry": "沿用", "plan": "自主判断", "open": "未决"}


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("字段不可留空")
    return value.strip()


def key(value):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", value) or Path(value).is_reserved():
        raise ValueError(f"代号须用小写字母开头，可含数字、-、_，最多 48 位：{value}")
    return value


def pairs(values):
    result = {}
    for item in values:
        name, _, value = item.partition("=")
        if key(name) in result:
            raise ValueError(f"同一步重复指定 {name}")
        result[name] = text(value)
    return result


def normal(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"不跟随链接：{path}")
    return path


def artifact(name):
    path = Path(name)
    if path.anchor or ".." in path.parts or ":" in name or not path.parts:
        raise ValueError(f"只接受本工作区内的相对路径：{name}")
    current = ROOT
    for part in path.parts:
        current = normal(current / part)
    resolved = current.resolve()
    if not resolved.is_relative_to(ROOT) or not current.is_file():
        raise ValueError(f"找不到工作区普通文件：{name}")
    return resolved


def fingerprint(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


class Task:
    def __init__(self, name):
        self.name = key(name)
        self.folder = normal(normal(TASKS) / name)
        self.events = []
        self.fields = {}
        self.origins = {}
        self.needs = {}
        self.results = {}
        self.files = {}
        self.pending = {}
        self.revision = 0
        self.state = None
        if self.folder.exists():
            for path in sorted(self.folder.iterdir()):
                if path.name.startswith(".writing-"):
                    continue
                if path.name != self.filename():
                    raise ValueError(f"记录缺号或混入未知文件：{path}")
                event = json.loads(normal(path).read_text(encoding="utf-8"))
                if event["version"] != 1 or event["task"] != name:
                    raise ValueError(f"任务名或记录版本不符：{path}")
                self.apply(event)
            if not self.events:
                raise ValueError(f"任务没有已保存的起点：{self.folder}")

    def filename(self):
        return f"{len(self.events) + 1:06d}.json"

    def apply(self, event):
        number = len(self.events) + 1
        kind = event["kind"]
        if event["at"] != number - 1:
            raise ValueError(f"记录已变化。先查看 {self.name}，当前序号 {number - 1}")
        if kind == "start":
            if self.events:
                raise ValueError("同名任务已存在")
        elif kind not in ("change", "log") or not self.events:
            raise ValueError("任务不存在或事件类型不符")
        for field in FIELDS:
            if field in event:
                self.fields[field] = text(event[field])
                self.origins[field] = number
        if kind in ("start", "change"):
            text(event["source"])
            needs = pairs(event.get("need", []))
            dropped = event.get("drop", [])
            if kind == "change":
                text(event["impact"])
                if not (needs or dropped or event.get("recheck") or {"goal", "stage", "scope"} & event.keys()):
                    raise ValueError("请写明用户更改的要求、目标、阶段或权限")
            for name in dropped:
                if name not in self.needs or name in needs:
                    raise ValueError(f"无法撤销该验收项：{name}")
                del self.needs[name]
                self.results.pop(name, None)
            for name, value in needs.items():
                if self.needs.get(name) != value:
                    self.results.pop(name, None)
                    self.needs[name] = value
            for name in event.get("recheck", []):
                if name not in self.needs:
                    raise ValueError(f"无法复核不存在的验收项：{name}")
                self.results.pop(name, None)
            if not self.needs or not {"stage", "scope", "goal"} <= self.fields.keys():
                raise ValueError("需要目标、阶段、范围及至少一个验收项")
            self.revision = number
        else:
            if self.state in ("done", "stopped"):
                raise ValueError("任务已结束。只有用户的新决定可重新打开")
            if event["basis"] != self.revision:
                raise ValueError("操作依据的要求版本不符")
            text(event["action"])
            text(event["proof"])
            if bool(event.get("drift")) != bool(event.get("impact")):
                raise ValueError("偏航需同时写明首处证据和影响")
            seen = set()
            for state in RESULTS:
                for name in event.get(state, []):
                    if name in seen or name not in self.needs:
                        raise ValueError(f"验收项重复或不存在：{name}")
                    seen.add(name)
                    self.results[name] = (state, number)
            pending = pairs(event.get("pending", []))
            for name, value in pending.items():
                if name in self.pending:
                    raise ValueError(f"已经待核：{name}")
                self.pending[name] = value
            for name in pairs(event.get("receipt", [])):
                if name not in self.pending or name in pending:
                    raise ValueError(f"无对应的先前待核操作：{name}")
                del self.pending[name]
            for name, digest in event.get("files", {}).items():
                self.files[name] = (digest, number)
        # Revising a paused task does not satisfy its outstanding conditions.
        default = "paused" if kind == "change" and self.state == "paused" else "active"
        self.state = event.get("state", default)
        if self.state not in STATES:
            raise ValueError("无法识别任务状态")
        if self.state == "done":
            if self.pending or any(self.results.get(k, (None,))[0] != "verified" for k in self.needs):
                raise ValueError("仍有待核动作或未验证的要求。记录进度、暂停或如实终止")
        if self.state in ("active", "paused"):
            text(event.get("next"))
        self.events.append(event)

    def append(self, args):
        event = {k: v for k, v in vars(args).items() if v is not None}
        event.update(version=1, time=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if args.kind == "start":
            event["at"] = 0
        if args.kind == "log":
            event["basis"] = self.revision
            event["files"] = {}
            for raw in event.pop("file", []):
                path = artifact(raw)
                event["files"][path.relative_to(ROOT).as_posix()] = fingerprint(path)
        path = self.folder / self.filename()
        self.apply(event)
        # Publish only a complete event. A second writer at the same position loses.
        self.folder.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", dir=self.folder, prefix=".writing-",
                                encoding="utf-8", delete_on_close=False) as tmp:
            json.dump(event, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.close()
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                raise ValueError("另一会话已更新，请重新查看任务") from None
        print(f"{self.title()} · {path.relative_to(ROOT)}")

    def title(self):
        return f"{self.name} #{len(self.events)} {STATES[self.state]} · {self.fields['goal']}"

    @property
    def closed(self):
        return self.state in ("done", "stopped")

    def show(self):
        print(self.title())
        if not self.closed:
            current = datetime.now().astimezone().isoformat(timespec="minutes")
            print(f"本机当前时间 {current} · 接续前核对仍有效的限制")
        label = "历史依据" if self.closed else "最近决定"
        print(f"{label} {self.origin(self.revision)} · {self.events[self.revision - 1]['source']}")
        for field, label in FIELDS.items():
            if field == "goal" or (self.closed and field in ("stage", "plan")):
                continue
            source = " " + self.origin(self.origins[field]) if field in ("scope", "stage") else ""
            print(f"{label}{source}　{self.fields.get(field, '未记录')}")
        for name, value in self.needs.items():
            result = "待做"
            if name in self.results:
                state, number = self.results[name]
                result = f"{RESULTS[state]} #{number}"
            print(f"[{result}] {name}　{value}")
        for name, (_, number) in self.files.items():
            print(f"成果 #{number}　{name}")
        for name, value in self.pending.items():
            print(f"结果未知，先核回执 [{name}]　{value}")
        for entry in reversed(self.events):
            if entry["kind"] == "log":
                print(f"最近操作（依据 #{entry['basis']}）　{entry['action']} · {entry['proof']}")
                break
        if not self.closed and self.events[-1].get("next"):
            print(f"下一步　{self.events[-1]['next']}")
        if self.events[-1]["kind"] == "change":
            print(f"本次变更影响　{self.events[-1]['impact']}")

    def origin(self, number):
        local = datetime.fromisoformat(self.events[number - 1]["time"]).astimezone()
        return f"#{number}（记录于 {local.isoformat(timespec='minutes')}）"

    def verify(self, names):
        ok = True
        for raw in names:
            name = Path(raw).as_posix()
            # Old events stored the caller's spelling. Narrow the search without
            # touching other artifacts, then let the filesystem decide equivalence.
            candidates = [p for p in self.files if p.casefold() == name.casefold()]
            if not candidates:
                print(f"无文件记录　{name}")
                ok = False
                continue
            try:
                path = artifact(raw)
                matches = []
                for key in candidates:
                    try:
                        if key == name or str(artifact(key)) == str(path):
                            matches.append(self.files[key])
                    except (OSError, ValueError):
                        continue
                if not matches:
                    print(f"无文件记录　{name}")
                    ok = False
                    continue
                previous, number = max(matches, key=lambda info: info[1])
                current = fingerprint(path)
            except (OSError, ValueError) as exc:
                print(f"无法核对　{name} · {exc}")
                ok = False
                continue
            same = previous == current
            print(f"{'一致' if same else '不一致'} #{number}　{name} · 记录 {previous} · 现有 {current}")
            ok &= same
        return 0 if ok else 1


def arguments():
    parser = argparse.ArgumentParser(description="查看或更新本工作区获准保留的任务")
    commands = parser.add_subparsers(dest="kind")
    for kind in ("show", "history", "verify", "start", "change", "log"):
        command = commands.add_parser(kind)
        command.add_argument("task", nargs="?" if kind == "show" else None)
        if kind == "verify":
            command.add_argument("paths", nargs="+")
        if kind in ("show", "history", "verify"):
            continue
        if kind != "start":
            command.add_argument("--at", type=int, required=True)
        for field in ("carry", "plan", "open"):
            command.add_argument("--" + field, type=text)
        command.add_argument("--next", type=text, required=kind != "log")
        if kind == "log":
            command.add_argument("--state", choices=STATES)
            for field in ("action", "proof", "drift", "impact"):
                command.add_argument("--" + field, type=text, required=field in ("action", "proof"))
            for field in ("file", "pending", "receipt", *RESULTS):
                command.add_argument("--" + field, action="append", type=text)
        else:
            command.add_argument("--source", type=text, required=True)
            for field in ("goal", "stage", "scope"):
                command.add_argument("--" + field, type=text, required=kind == "start")
            command.add_argument("--need", action="append", required=kind == "start")
            if kind == "change":
                command.add_argument("--state", choices=("active", "paused"),
                                     help="普通修订保留暂停，确认恢复时指定 active")
                command.add_argument("--impact", type=text, required=True)
                command.add_argument("--drop", action="append")
                command.add_argument("--recheck", action="append", help="原结果因输入变化失效的验收项")
    return parser.parse_args()


def main():
    args = arguments()
    if not getattr(args, "task", None):
        items = [Task(p.name) for p in sorted(normal(TASKS).iterdir())] if TASKS.exists() else []
        active = [item for item in items if not item.closed]
        if len(active) == 1:
            active[0].show()
        elif active:
            print("有多条未完任务。先结合本次指示判断，无法区分时只问选择。")
            for item in active:
                print(item.title())
        else:
            print("没有未完任务。")
        return 0
    task = Task(args.task)
    if args.kind == "start":
        task.append(args)
    elif not task.events:
        raise ValueError(f"任务不存在：{args.task}")
    elif args.kind == "show":
        task.show()
    elif args.kind == "history":
        for index, event in enumerate(task.events, 1):
            print(f"#{index}", json.dumps(event, ensure_ascii=False))
    elif args.kind == "verify":
        return task.verify(args.paths)
    else:
        task.append(args)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"记录未能读取或更新，请核对原件。{exc}", file=sys.stderr)
        sys.exit(2)
