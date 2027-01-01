import os

# no windows on the desktop: one a test leaves open gets in the way, and hangs while no test runs the event loop
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
