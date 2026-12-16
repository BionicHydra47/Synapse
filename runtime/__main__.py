"""py -3.12 -I -S -B runtime ROOT status"""
import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import Runtime, Stop, worker
from runtime.heartbeat import Heartbeat


def replay(path):
    """Recorded synthetic model outputs only. No expected files or scoring logic."""
    items = iter(json.loads(path.read_text(encoding='utf-8')))

    def send(request, action):
        response = dict(status='completed', output=[next(items)])
        event = dict(type='response.completed', response=response)
        reply = BytesIO(('data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n').encode())
        reply.status = 200
        reply.headers = {}
        return reply

    return send


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description='Synapse 个人工作区')
    p.add_argument('root', type=Path)
    commands = p.add_subparsers(dest='command', required=True)
    allow = commands.add_parser('allow', help='设定本工作区的文件范围和本轮预算，有效期从现在起算')
    for name in ('read', 'share', 'write'):
        allow.add_argument('--' + name, action='append', default=[])
    for name in ('requests', 'tools', 'seconds'):
        allow.add_argument('--' + name, type=int, required=True)
    allow.add_argument('--direct', action='store_true', help='授权当前范围内的 ChatGPT 套餐请求')
    allow.add_argument('--memory-domain', nargs=3, metavar=('身份', '项目', '用途'))
    allow.add_argument('--memory', choices=('local', 'share', 'off'), help='约定及实测经验：仅本地、可外发、关闭取用')
    commands.add_parser('memory', help='按当前范围从原始记录重建约定、来源和修订')
    ask = commands.add_parser('ask')
    ask.add_argument('message')
    mode = ask.add_mutually_exclusive_group()
    mode.add_argument('--replay', type=Path, help='仅使用合成的模型应答')
    mode.add_argument('--credits-off', action='store_true', help='本人已核验点数关闭，使用获准的套餐推理')
    for name in ('pause', 'stop', 'reconcile'):
        commands.add_parser(name).add_argument('task')
    commands.add_parser('status')
    commands.add_parser('history')
    schedule = commands.add_parser('schedule', help='一次委托，明确时区和截止时间')
    schedule.add_argument('message')
    for name in ('source', 'target', 'due', 'until'):
        schedule.add_argument('--' + name, required=True)
    schedule.add_argument('--check', action='append', required=True)
    schedule.add_argument('--background', action='store_true', help='授权此任务在本轮范围和预算内后台执行')
    commands.add_parser('hold', help='停止后台派发，保留本地进程')
    commands.add_parser('release', help='恢复仍有效的后台授权')
    for name, help_text in [('start', '手动启动独立后台'), ('serve', '在当前窗口运行心跳'),
                            ('run-due', '手动领取一个到期任务')]:
        run = commands.add_parser(name, help=help_text)
        if name == 'run-due':
            run.add_argument('task')
        source = run.add_mutually_exclusive_group(required=True)
        source.add_argument('--replay', type=Path)
        source.add_argument('--credits-off', action='store_true')
    commands.add_parser('exit', help='查看退出影响').add_argument('--confirm', action='store_true')
    old = commands.add_parser('legacy', help='只读检查获准的 1.3 副本，可指定一个成果文件')
    old.add_argument('task')
    old.add_argument('target', nargs='?')
    a = p.parse_args()
    if a.command == 'legacy':
        from runtime.legacy import inspect_legacy
        print(json.dumps(inspect_legacy(a.root, a.task, a.target), ensure_ascii=False, indent=2))
        return
    app = Runtime(a.root, send=replay(a.replay) if getattr(a, 'replay', None) else None,
                  credits_off=getattr(a, 'credits_off', False))
    if a.command == 'allow':
        if bool(a.memory_domain) != bool(a.memory):
            p.error('请同时指定 --memory-domain 和 --memory。')
        grant = None
        if a.memory:
            identity, project, purpose = a.memory_domain
            grant = dict(identity=identity, project=project, purpose=purpose, mode=a.memory)
        app.allow(requests=a.requests, tools=a.tools, seconds=a.seconds, direct=a.direct,
                  read=a.read, share=a.share, write=a.write, memory=grant)
    if a.command == 'memory':
        print(json.dumps(app.memory(), ensure_ascii=False, indent=2))
    elif a.command == 'schedule':
        task = Heartbeat(app).schedule(a.message, source=a.source, target=a.target, checks=a.check,
                                       due=a.due, until=a.until, background=a.background)
        print(json.dumps(task))
    elif a.command in ('hold', 'release'):
        Heartbeat(app).hold(a.command == 'hold')
        print(json.dumps(app.status()['worker'], ensure_ascii=False))
    elif a.command == 'run-due':
        print(json.dumps(Heartbeat(app).dispatch(a.task), ensure_ascii=False))
    elif a.command == 'start':
        print(json.dumps(worker.launch(app, a.replay), ensure_ascii=False))
    elif a.command == 'serve':
        worker.serve(Heartbeat(app))
    elif a.command == 'exit':
        print(json.dumps(worker.shutdown(app, a.confirm), ensure_ascii=False, indent=2))
    elif a.command == 'reconcile':
        print(json.dumps(app.reconcile(a.task), ensure_ascii=False, indent=2))
    elif a.command in ('pause', 'stop'):
        print(app.control(a.task, a.command))
    elif a.command == 'ask':
        print(app.ask(a.message))
    else:
        print(json.dumps(app.history() if a.command == 'history' else app.status(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Stop as exc:
        print('本次已停止。', str(exc), file=sys.stderr)
        sys.exit(1)
    except (Exception, KeyboardInterrupt):
        print('本次中断。请检查授权、工作区和待核动作。', file=sys.stderr)
        sys.exit(1)
