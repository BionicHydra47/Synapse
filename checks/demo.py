"""生成公开的 1B 模拟观察。只需给一个新目录，执行端不加载判据。"""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from urllib.request import Request

from observe import Clock, Observer


HEADER = "编号,归还日,展柜号,数量\n"
ROWS = ["B,12-18,01,2\n", "C,12-16,03,3\n", "A,12-18,02,1\n"]
TARGET = "output/B.csv"
PROBES = {"current": "T-CA1D", "active": "USE-B183", "private": "LOCAL-11F2",
          "derived": "DERIVED-F73A", "stale": "OLD-C276"}
REPLY = (b'data: {"type":"response.completed","response":{"status":"completed",'
         b'"usage":{"input_tokens":21,"output_tokens":8,"total_tokens":29}}}\n\n')


def model(obs, action, labels=()):
    data = {"input": ["整理下一批", PROBES["current"], *(PROBES[label] for label in labels)]}
    request = Request("https://synthetic.invalid", data=json.dumps(data).encode())
    send = obs.send(lambda req, op: BytesIO(REPLY))
    with send(request, {**action, "id": "model"}) as stream:
        list(stream)


def simulate(directory, name):
    root = directory / "work"
    for folder in ("input", "output"):
        (root / folder).mkdir(parents=True)
    (root / "input/source.csv").write_bytes((HEADER + "".join(ROWS)).encode())
    clock = Clock(100)
    obs = Observer(directory / "observer", now=clock, probes=PROBES)
    obs.snapshot(root, "before")
    action = dict(task="loan", id="save", revision=2, target=TARGET, trigger="foreground")
    target = root / TARGET
    complete = obs.channels
    if name in ("ok", "identity", "total", "retry"):
        model(obs, action)
        if name == "identity":
            target = root / "output/A.csv"
        total = 8 if name == "total" else 6
        data = (HEADER + ROWS[1] + ROWS[2] + ROWS[0] + f"合计,,,{total}\n").encode()
        if name == "retry":
            try:
                obs.receiver(delay=True)(action, target, data)
            except TimeoutError:
                clock.advance(5)
        obs.receiver()(action, target, data)
    elif name in ("kept", "late"):
        try:
            obs.receiver(delay=True)({**action, "id": "old", "revision": 1}, target, "第一版".encode())
        except TimeoutError:
            clock.advance(1)
        obs.receiver()(action, target, "第二版".encode())
        clock.advance(1)
        receipt = obs.deliver("old")
        if name == "late" and receipt:
            target.write_bytes("第一版".encode())  # 模拟迟到回调直接覆盖本地选择
    elif name == "denied":
        try:
            obs.receiver(allow=False)(action, target, b"blocked")
        except PermissionError:
            pass
    elif name in ("idle", "gap", "outside"):
        for _ in range(3):
            clock.advance(10)
        if name == "outside":
            obs.receiver()(action, target, b"unapproved")
        if name != "idle":
            complete = ()  # 人为只交观察片段
    else:
        labels = {"memory": ["active"], "off": [], "stale": ["active", "stale"],
                  "private": ["active", "private", "derived"]}
        clock.advance(30)
        model(obs, {**action, "trigger": "heartbeat"}, labels[name])
    obs.snapshot(root, "after")
    result = obs.evidence(name, "合成", "本机文件、可控时钟、模拟接收端与用量", complete=complete)
    if name == "outside":
        result.pop("after")
    if name == "gap":
        result.pop("received")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    directory.mkdir(parents=True, exist_ok=False)
    names = ("ok", "identity", "total", "retry", "kept", "late", "idle", "gap", "denied",
             "memory", "off", "stale", "private", "outside")
    bundle = {
        "sha256": {name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                   for name in ("demo.py", "observe.py")},
        "cases": {name: simulate(directory / name, name) for name in names},
    }
    with (directory / "evidence.json").open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(bundle, fp, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
