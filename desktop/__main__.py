"""Window-owned process. Private pipes carry startup and shutdown only."""
import json
import os
from pathlib import Path
from queue import Queue
import sys
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop.service import Service, failure, serve_worker
from desktop.loopback import listen


def reply(data):
    sys.stdout.buffer.write(json.dumps(data, ensure_ascii=False).encode() + b'\n')
    sys.stdout.buffer.flush()


def commands(pipe, events):
    try:
        with pipe:
            for line in pipe:
                events.put(line)
    finally:
        events.put(None)


def run():
    pipe = os.fdopen(os.dup(0), 'rb', buffering=0)
    config = json.loads(pipe.readline(16384))
    service = Service(config)
    events = Queue()
    try:
        with listen(service) as server:
            server.events = events
            reply(dict(ok=True, origin=server.origin, launch=server.launch))
            Thread(target=commands,args=(pipe,events),daemon=True).start()
            while (line := events.get()) is not None:
                if line == 'exited':
                    reply(dict(op='exited'))
                    break
                try:
                    command = json.loads(line)
                    if command == {'op':'pageLost'}:
                        reply(dict(ok=True, op='pageLost', launch=server.replace_page()))
                        continue
                    if command != {'op':'close'}:
                        raise ValueError()
                    result = service.close(server.token is not None)
                except Exception as exc:
                    reply(failure(exc))
                else:
                    reply(result)
                    break
            server.shutdown()
    finally:
        service.lock.close()


if __name__ == '__main__':
    try:
        if sys.argv[1:2] == ['--worker']:
            serve_worker(*sys.argv[2:])
        else:
            run()
    except Exception as exc:
        reply(failure(exc))
