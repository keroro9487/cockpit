"""Starts the app: `python path/to/app`, or `python -m app` in the folder above."""
import os
import sys

if not __package__:  # run by path: import from the folder above, not from this one
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from app import rename

rename.move()

from app import crash

crash.install()  # before the rest is imported, so that a missing package is reported too

from app.window import main

main()
