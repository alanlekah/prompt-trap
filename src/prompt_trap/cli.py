"""Command line: scan files or stdin and report traps. Exit 0 clean, 1 traps found, 2 usage or read error."""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from .detect import Trap, find_traps


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prompt-trap",
        description="Find instructions aimed at an AI inside untrusted text.",
        epilog="Exit status: 0 no traps, 1 traps found, 2 usage error or a file that could not be read.",
    )
    add = parser.add_argument
    add("files", nargs="*", default=["-"], metavar="FILE", help="UTF-8 file, or - for stdin (the default)")
    add("--html", action="store_true", help="treat all input as HTML (automatic for .html and .htm files)")
    add("--json", action="store_true", help="print a JSON array instead of lines")
    return parser


def _read(name: str) -> str:
    data = sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
    # Strict: undecodable bytes could hide text from the patterns, and "clean" would then be a false promise.
    return data.decode("utf-8")


def _printable(line: str) -> str:
    # Excerpts are untrusted. Terminal escape sequences in them must not reach the terminal.
    return "".join(char if char.isprintable() else "\ufffd" for char in line)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    found: list[tuple[str, Trap]] = []
    failed = False
    for name in args.files:
        label = "<stdin>" if name == "-" else name
        try:
            source = _read(name)
        except (OSError, UnicodeDecodeError) as error:
            reason = error.strerror if isinstance(error, OSError) else "not valid UTF-8"
            print(_printable(f"prompt-trap: {label}: {reason}"), file=sys.stderr)
            failed = True
            continue
        is_html = args.html or Path(name).suffix.lower() in {".html", ".htm"}
        traps = find_traps(html=source) if is_html else find_traps(source)
        found += [(label, trap) for trap in traps]

    if args.json:
        # The default ASCII output also escapes control characters, so it is safe to print.
        print(json.dumps([{"file": label, **asdict(trap)} for label, trap in found], indent=2))
    else:
        # One passage can hold several traps, for example an address and a demanded word. Print its line once.
        for line in dict.fromkeys(f"{label}: {trap.kind}: {trap.text}" for label, trap in found):
            print(_printable(line))
    if failed:
        return 2
    return 1 if found else 0
