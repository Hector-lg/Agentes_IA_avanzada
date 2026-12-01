"""``python -m basecards.plataforma verificar-auditoria``."""

from __future__ import annotations

import sys

from basecards.plataforma.auditoria import cli


def main(argv: list[str] | None = None) -> int:
    """Recorre la cadena y devuelve 0, 1 o 2."""
    return cli(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
