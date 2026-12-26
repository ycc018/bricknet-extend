"""Run the full loop locally with python -m pipeline."""

import sys

def main(argv=None):
    # Run before importing the heavy pipeline modules, including on a fresh install.
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "doctor":
        from .doctor import main as diagnose

        return diagnose(args[1:])
    from .cli import main as run

    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
