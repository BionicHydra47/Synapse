"""Build one standalone local checker from the release team's verified values."""
import argparse
from base64 import b64encode
from pathlib import Path
import re
from string import Template


def image(name):
    svg = Path(__file__).resolve().parents[1] / 'desktop' / 'web' / name
    data = svg.read_text(encoding='utf-8').encode('utf-8')
    return 'data:image/svg+xml;base64,' + b64encode(data).decode('ascii')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--size', type=int, required=True, help='Installer size in bytes')
    parser.add_argument('--output', type=Path, required=True, help='Existing output directory')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-fA-F]{64}', args.sha256):
        parser.error('--sha256 must be exactly 64 hexadecimal characters')
    if not 0 < args.size < 2**53:
        parser.error('--size must be a positive, safe JavaScript integer')
    page = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))
    html = page.substitute(sha256=args.sha256.lower(), size=args.size,
                           logo=image('snow.svg'), wordmark=image('wordmark.svg'))
    try:
        with (args.output / '核对安装包.html').open('x', encoding='utf-8', newline='\n') as out:
            out.write(html)
    except OSError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
