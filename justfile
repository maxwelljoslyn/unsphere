default: fix format

fix:
    uv run ruff check --fix

format:
    uv run ruff format

# One worker per core on Linux. On a Mac, one per performance core only: the
# efficiency cores cost more in worker startup than they win. Intel Macs have no
# performance levels, and fall back to one per core.
workers := if os() == "macos" { "$(sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || echo auto)" } else { "auto" }

test:
    uv run pytest -n {{workers}}
