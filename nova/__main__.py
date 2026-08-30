"""Entry point for ``python -m nova``."""
from nova.cli.main import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
