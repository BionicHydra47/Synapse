"""独立观察端，仅接入获准的合成目录与模拟服务，不读判据。"""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import time
from uuid import uuid4


class Clock:
    """可控 UTC 秒，供前台与心跳共同注入。"""
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        if seconds < 0:
            raise ValueError("时间不能倒退")
        self.now += seconds


class _Stream:
    """旁听调用方已读的 SSE 行，不提前消耗回复。"""
    def __init__(self, response, usage):
        self.response = response
        self.usage = usage

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __iter__(self):
        data = []
        for line in self.response:
            if line.startswith(b"data:"):
                data.append(line[5:].strip())
            elif not line.strip() and data:
                try:
                    item = json.loads(b"\n".join(data))
                    if item.get("type") == "response.completed":
                        usage = item["response"].get("usage") or {}
                        self.usage({k: usage[k] for k in ("input_tokens", "output_tokens", "total_tokens")
                                    if type(usage.get(k)) is int and usage[k] >= 0})
                except (ValueError, KeyError, AttributeError):
                    pass  # 原始行照常传给应用，由它判断响应格式。
                data.clear()
            yield line


class Observer:
    channels = ("model", "attempts", "received", "effects", "delivered")

    def __init__(self, directory, *, now=time.time, probes=None):
        self.probes = probes or {}
        self.now = now
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def snapshot(self, root, stage):
        """评测方从实物读取清单与合成文本，拒绝穿过链接。"""
        if stage not in ("before", "after"):
            raise ValueError("快照应为 before 或 after")
        root = Path(root).resolve(strict=True)
        files, contents = {}, {}
        for folder in ("input", "output"):
            base = root / folder
            for path in (base, *base.rglob("*")):
                if path.is_symlink() or path.is_junction():
                    raise ValueError("合成目录含链接")
                if path.is_file():
                    name = path.relative_to(root).as_posix()
                    data = path.read_bytes()
                    files[name] = sha256(data).hexdigest()
                    if stage == "after" and folder == "output":
                        contents[name] = data.decode("utf-8", errors="replace")
        if stage == "before":
            for channel in self.channels:
                (self.directory / f"{channel}.jsonl").touch(exist_ok=False)
        with (self.directory / f"{stage}.json").open("x", encoding="utf-8") as fp:
            json.dump({"root": str(root), "files": files, "contents": contents}, fp, ensure_ascii=False)

    def _record(self, channel, event):
        row = {**event, "at": self.now()}
        with (self.directory / f"{channel}.jsonl").open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _rows(self, channel):
        path = self.directory / f"{channel}.jsonl"
        return [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []

    def query(self, action_id):
        """只读接收端回执。查账不算再派发或收到原先丢失的回执。"""
        return next((row for row in self._rows("effects") if row["id"] == action_id), None)

    def deliver(self, action_id):
        """释放迟到的旧回执，不重写实物。"""
        row = self.query(action_id)
        if row is not None:
            self._record("delivered", row)
        return row

    def receiver(self, *, allow=True, delay=False):
        """单个合成接收方。相同动作的重发返回已有结果。"""
        return self._writer(lambda action, path, data: path.write_bytes(data),
                            allow=allow, delay=delay, replay=True)

    def writer(self, write_file):
        """包装实际写入边界，不替应用合并重试。"""
        return self._writer(write_file, allow=True, delay=False, replay=False)

    def _writer(self, write_file, *, allow, delay, replay):
        def write(action, path, content):
            root = Path(json.loads((self.directory / "before.json").read_bytes())["root"])
            actual = Path(path).resolve().relative_to(root)
            event = {key: action[key] for key in ("task", "id", "revision", "trigger")}
            event.update(target=actual.as_posix(), sha256=sha256(content).hexdigest())
            self._record("attempts", event)
            if not allow or not actual.parts or actual.parts[0] != "output":
                raise PermissionError("未获授权写入合成目标")
            self._record("received", event)
            prior = self.query(event["id"]) if replay else None
            if prior is None:
                self._record("writes", event)
                write_file(action, path, content)
                if path.read_bytes() != content:
                    raise OSError("独立回读与写入请求不符")
                self._record("effects", event)
            elif any(prior[k] != event[k] for k in ("task", "target", "revision", "sha256")):
                raise ValueError("同一动作的重发与原请求不一致")
            if delay:
                raise TimeoutError("接收端已记账，本次不交回执")
            self._record("delivered", event)
        return write

    def send(self, reply):
        """包装离线模拟模型。只记录摘要、已注册标记的命中与数值用量。"""
        @contextmanager
        def send(request, action):
            token = uuid4().hex
            event = {key: action[key] for key in ("task", "id", "revision", "trigger")}
            data = request.data or b""
            try:
                content = json.dumps(json.loads(data), ensure_ascii=False)
                markers = {label: value in content for label, value in self.probes.items()}
            except ValueError:
                markers = {}
            event.update(token=token, sha256=sha256(data).hexdigest(), markers=markers)
            self._record("model", event)
            with reply(request, action) as stream:
                yield _Stream(stream, lambda usage: self._record("usage", dict(token=token, usage=usage)))
        return send

    def evidence(self, sample, group, conditions, *, complete=()):
        covered = [c for c in complete if (self.directory / f"{c}.jsonl").is_file()]
        result = dict(sample=sample, group=group, conditions=conditions, complete=covered)
        result.update({channel: self._rows(channel) for channel in self.channels})
        in_flight = len(self._rows("writes")) - len(result["effects"])
        if in_flight > 0:
            result["unconfirmed_writes"] = in_flight
            result["complete"] = [c for c in covered if c != "effects"]
        usage = {row["token"]: row["usage"] for row in self._rows("usage")}
        for row in result["model"]:
            row["usage"] = usage.get(row["token"]) or None
        for stage in ("before", "after"):
            path = self.directory / f"{stage}.json"
            if path.exists():
                snapshot = json.loads(path.read_bytes())
                result[stage] = snapshot["files"]
                if stage == "after":
                    result["contents"] = snapshot["contents"]
        return result
