"""Module 4 analysis pipeline (spec sections 6 and 7).

Runs in two places with the same code: the Modal function (default) and the
local GPU worker (fallback). It talks to Supabase and R2 itself, so it does not
import the FastAPI app, and heavy libraries (CrisperWhisper, NVML) are imported
only when used, so the backend and the tests can import it without them.
"""
