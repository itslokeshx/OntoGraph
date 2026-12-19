"""Allow `python -m ontograph` invocation."""

from ontograph.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
