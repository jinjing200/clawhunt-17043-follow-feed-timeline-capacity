"""CLI entrypoint kept stable across the refactor.

    python3 -m feed.cli run --input <dir> --out <dir> [--as-of YYYY-MM-DD] [--resume]

Fault injection: FEED_CRASH_AFTER=k makes the process die with exit code 137
right after the k-th request timeline has been written, without writing any
completion marker.  A following run with --resume on the same --out must
converge to byte-identical output.
"""
import argparse
import os
import sys

from . import engine
from .spec import date_ok


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m feed.cli")
    sub = parser.add_subparsers(dest="cmd")
    run = sub.add_parser("run")
    run.add_argument("--input", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--as-of", dest="as_of", default=None)
    run.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd != "run":
        parser.print_help()
        return 2
    if args.as_of is not None and not date_ok(args.as_of):
        sys.stderr.write("invalid --as-of date: %r (expected YYYY-MM-DD)\n" % (args.as_of,))
        return 2
    crash_after = None
    raw = os.environ.get("FEED_CRASH_AFTER", "").strip()
    if raw:
        try:
            crash_after = int(raw)
        except ValueError:
            sys.stderr.write("invalid FEED_CRASH_AFTER: %r\n" % (raw,))
            return 2
    return engine.run(args.input, args.out, as_of=args.as_of, resume=args.resume,
                      crash_after=crash_after) or 0


if __name__ == "__main__":
    sys.exit(main())
