"""Read only this run's synthetic sample. The receipt is separate from the client log."""
import json
import os
from pathlib import Path
import re
import sys


def main(directory, call_id):
    value = (directory / 'sample.txt').read_text(encoding='ascii')
    if not re.fullmatch('[0-9a-f]{24}', value):
        return 1
    with (directory / 'receipt.json').open('x', encoding='utf-8') as out:
        json.dump(dict(tool='synapse.read_value', call_id=call_id, arguments={'key': 'sample'},
                       value=value, pid=os.getpid()), out)
    sys.stdout.write(value)
    return 0


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1]), sys.argv[2]))
