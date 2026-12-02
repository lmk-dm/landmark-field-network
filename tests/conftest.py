"""Product CI defaults for Field Network."""

from __future__ import annotations

import os

# Product path: HTTP ECONOMICS_URL only — never in-process Python run_dcf*.
os.environ.setdefault("LANDMARK_ECONOMICS_FORBID_INPROC_DCF", "1")
