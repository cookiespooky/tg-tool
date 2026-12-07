"""The command contract every core tool follows (docs/contract.md).

- `--json` prints data with English keys to stdout; without it, a short English summary.
- Errors go to stderr with a hint on what to pass instead, and a non-zero exit code.
- Anything that writes takes `--dry-run`: it reports what it would do and changes nothing.
- Nothing leaves the machine without an explicit flag; that flag belongs to the tool, not to this module.

Usage in a tool:

    p = argparse.ArgumentParser(prog='tg-tool account')
    cli.add_common(p, writes=True)
    args = p.parse_args()
    ...
    cli.emit(args, {'tasks': rows}, lambda d: f"{len(d['tasks'])} open tasks")
    cli.fail('no such note: x.md', hint='pass a path relative to the vault root', args=args)
"""
import json
import sys

OK = 0
FAILED = 1        # the action ran and did not succeed (network, missing file, bad data)
USAGE = 2         # wrong arguments; the hint says what to pass
REFUSED = 3       # a guard refused: would write outside the vault, send without the flag, overwrite


def add_common(parser, writes=False):
    """Add the shared flags. A tool that writes gets `--dry-run` as well."""
    parser.add_argument('--json', action='store_true', help='print data as JSON with English keys')
    if writes:
        parser.add_argument('--dry-run', action='store_true', help='report what would change; write nothing')
    return parser


def wants_json(args):
    return bool(getattr(args, 'json', False))


def dry(args):
    return bool(getattr(args, 'dry_run', False))


def emit(args, data, summary=None):
    """Print the result: JSON with `--json`, otherwise the summary (a string or a function of the data)."""
    if wants_json(args):
        json.dump(data, sys.stdout, ensure_ascii=False, indent=1, default=str)
        sys.stdout.write('\n')
    elif summary is not None:
        text = summary(data) if callable(summary) else summary
        if text:
            print(text)
    sys.stdout.flush()


def fail(message, hint=None, code=FAILED, args=None):
    """Stop with an error on stderr; with `--json` the error is JSON too, so a model can parse it."""
    if args is not None and wants_json(args):
        sys.stderr.write(json.dumps({'error': message, 'hint': hint, 'code': code}, ensure_ascii=False) + '\n')
    else:
        sys.stderr.write(f'error: {message}\n' + (f'hint: {hint}\n' if hint else ''))
    sys.exit(code)
