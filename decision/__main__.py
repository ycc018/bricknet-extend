"""Manual exchange mode. Use python -m pipeline for the integrated loop."""

from pipeline import cli


def parser():
    return cli.parser(integrated=False)


def main(argv=None):
    return cli.main(argv, integrated=False)


if __name__ == "__main__":
    raise SystemExit(main())
