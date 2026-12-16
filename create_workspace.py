"""Install just the reusable runtime into a new, independent directory."""
import argparse
from pathlib import Path
import shutil
import sys

SOURCE = Path(__file__).resolve().parent
FILES = ("AGENTS.md", "用法.md", "synapse.py", "synapse.ps1")


def create(target):
    root = target.resolve()
    if root.is_relative_to(SOURCE):
        raise ValueError("工作区应在开发仓库外")
    root.mkdir(parents=True, exist_ok=False)
    for name in FILES:
        shutil.copyfile(SOURCE / "workspace" / name, root / name)
    return root


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="创建独立试用工作区，不覆盖现有目录")
    parser.add_argument("directory", type=Path)
    try:
        print(create(parser.parse_args().directory))
    except (OSError, ValueError) as error:
        parser.error(str(error))
