#!/usr/bin/env python3
"""Single-command entry point.

    python run.py "your natural-language instruction"
    python run.py                 # interactive
    python run.py --metrics       # learning curves per pattern
    python run.py --memory        # dump memory state
"""
import sys

from agent.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
