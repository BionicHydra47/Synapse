"""py -3.12 -I -S -B plan status"""
import argparse
import json
import os
from pathlib import Path
import sys
import time

from app import execute
from channel import direct


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Synapse · 独立核验 ChatGPT 套餐，默认只查本机连接')
    parser.add_argument('action', nargs='?', default='status',
                        choices=['status', 'login', 'models', 'probe', 'disconnect'])
    parser.add_argument('--evidence', type=Path, help='仓库外的证据根目录，每次创建新子目录')
    parser.add_argument('--consent', action='store_true', help='login 复登时主动补授权')
    boundary = parser.add_mutually_exclusive_group()
    boundary.add_argument('--credits-off', action='store_true', help='已确认个人套餐的应用点数总开关已关闭')
    boundary.add_argument('--weekly-cap', type=int, help='已确认应用周上限百分比，1 至 99')
    parser.add_argument('--model', help='probe 使用本连接目录列出的 slug')
    parser.add_argument('--effort', help='probe 选用目录已列出的推理档位，省略则用服务默认值')
    args = parser.parse_args()
    if args.action != 'status' and not args.evidence:
        parser.error('请用 --evidence 指定证据目录')
    if args.action in ('models', 'probe') and not (args.credits_off or 0 < (args.weekly_cap or 0) < 100):
        parser.error('先核实应用点数已关闭或本应用周上限低于 100%，请勿猜测')
    if args.action == 'probe' and not args.model:
        parser.error('先运行 models 查看目录，再用 --model 选择模型')
    if args.action == 'login':
        print('Continue with ChatGPT · 请在系统浏览器中自行登录和选择套餐。此命令不发起推理。',
              file=sys.stderr, flush=True)
    root = Path(os.environ['LOCALAPPDATA']) / 'Synapse' / 'plan'
    report = execute(**vars(args), home=root, send=direct, open_browser=os.startfile, now=time.time)
    print(json.dumps(report, indent=2))
    if report.get('revocation_confirmed') is False:
        print('本机已停止使用，远端撤销未确认。可在 ChatGPT 设置的登录连接中核对。', file=sys.stderr)
    if 'error' in report:
        print('本次已停止。请核对授权和应用用量，切勿重复发起探针。', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt):
        # A browser, file-system or network exception may contain sensitive inputs.
        print('执行中止。请核对证据目录和连接状态，不要自动重试。', file=sys.stderr)
        sys.exit(1)
