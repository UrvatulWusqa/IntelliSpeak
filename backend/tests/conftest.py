"""Shared test setup."""

import os

# The app must never sweep the live project's script jobs from a test run, even
# if a test starts the app's lifespan.
os.environ["JOB_SWEEP_ENABLED"] = "false"
os.environ["IMPORT_CLEANUP_ENABLED"] = "false"
os.environ["WATCHDOG_ENABLED"] = "false"
os.environ["RETENTION_ENABLED"] = "false"
os.environ["HEALTH_PROBES_ENABLED"] = "false"
# Tests that need LibreOffice build their own converter; the app never probes for it.
os.environ["LIBREOFFICE_ENABLED"] = "false"
