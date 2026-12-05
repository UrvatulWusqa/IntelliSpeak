"""python -m tests.prompt_eval [--only b01,b03] [--no-fix] [--out report.md]

Calls the real Gemini API with the key in the repository's .env: about 20 to
30 requests for all 10 briefs, so run it at most once a day on the free plan.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from app.core.config import get_settings
from app.services.llm.gemini_gateway import GeminiGateway

from . import HERE, load_briefs, render_report, run_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.prompt_eval", description=__doc__.split("\n\n")[0])
    parser.add_argument("--only", help="comma-separated brief ids, e.g. b01,b03")
    parser.add_argument("--no-fix", action="store_true", help="skip the length-fix call (fewer requests)")
    parser.add_argument("--out", help="report path (default tests/prompt_eval/reports/<date>.md)")
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.gemini_fake:
        print("GEMINI_FAKE is on: this check needs real Gemini output. Unset GEMINI_FAKE and try again.")
        return 2
    if not settings.gemini_api_key:
        print("GEMINI_API_KEY is not set in the repository .env.")
        return 2

    briefs = load_briefs()
    if args.only:
        wanted = {b.strip() for b in args.only.split(",")}
        briefs = [b for b in briefs if b["id"] in wanted]
        if not briefs:
            print(f"No briefs match {args.only}.")
            return 2

    started = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"Running {len(briefs)} brief(s) against {settings.gemini_model_main} …")

    async def run():
        gateway = GeminiGateway(settings)
        try:
            return await run_all(gateway, settings, briefs, fix=not args.no_fix)
        finally:
            await gateway.aclose()

    results = asyncio.run(run())
    out = Path(args.out) if args.out else HERE / "reports" / f"{datetime.now():%Y-%m-%d-%H%M}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_report(results, model=settings.gemini_model_main, started=started), encoding="utf-8")
    passed = sum(r.passed for r in results)
    print(f"Automatic checks passed for {passed} of {len(results)} briefs. Report: {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
