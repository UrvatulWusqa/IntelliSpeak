"""Sets the recordings bucket's CORS and lifecycle rules (Module 4 spec 6.14 and 9).

    python scripts/r2_setup.py --dry-run    # show current and planned settings
    python scripts/r2_setup.py              # apply, then read both back

Needs an R2 "Admin Read & Write" token in R2_ADMIN_ACCESS_KEY_ID and
R2_ADMIN_SECRET_ACCESS_KEY (the app's object-only key can't change bucket
settings). Reads the repo's .env; environment variables win. Delete the admin
token in the Cloudflare dashboard once this has run.

* CORS: the browser PUTs to presigned links and GETs for playback, only from
  CORS_ORIGINS, sending Content-Type and reading ETag.
* Lifecycle: objects are deleted 15 days after upload as a backup to the
  backend's 14-day retention task, and unfinished multipart uploads after 1
  day. This replaces the bucket's lifecycle rules, including R2's default
  7-day multipart rule, which the 1-day rule covers.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIFECYCLE_DAYS = 15
MULTIPART_DAYS = 1


def load_env(path: Path = ROOT / ".env") -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return {**values, **{k: v for k, v in os.environ.items() if k.startswith(("R2_", "CORS_"))}}


def cors_rules(origins: list[str]) -> dict:
    return {"CORSRules": [{
        "ID": "browser-uploads-and-playback",
        "AllowedOrigins": origins,
        "AllowedMethods": ["PUT", "GET"],
        "AllowedHeaders": ["Content-Type"],
        "ExposeHeaders": ["ETag"],
        "MaxAgeSeconds": 3600,
    }]}


def lifecycle_rules(days: int = LIFECYCLE_DAYS, multipart_days: int = MULTIPART_DAYS) -> dict:
    return {"Rules": [{
        "ID": f"delete-recordings-after-{days}-days",
        "Status": "Enabled",
        "Filter": {"Prefix": ""},
        "Expiration": {"Days": days},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": multipart_days},
    }]}


def origins_from(env: dict[str, str]) -> list[str]:
    origins = [o.strip().rstrip("/") for o in env.get("CORS_ORIGINS", "").split(",") if o.strip()]
    if not origins or "*" in origins:
        raise SystemExit("CORS_ORIGINS must list the frontend origins (no '*')")
    return origins


def client(env: dict[str, str]):
    import boto3
    from botocore.config import Config

    missing = [k for k in ("R2_ACCOUNT_ID", "R2_ADMIN_ACCESS_KEY_ID", "R2_ADMIN_SECRET_ACCESS_KEY") if not env.get(k)]
    if missing:
        raise SystemExit(f"missing in .env: {', '.join(missing)}")
    return boto3.client(
        "s3", endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com", region_name="auto",
        aws_access_key_id=env["R2_ADMIN_ACCESS_KEY_ID"], aws_secret_access_key=env["R2_ADMIN_SECRET_ACCESS_KEY"],
        config=Config(request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def current(s3, bucket: str) -> dict:
    from botocore.exceptions import ClientError

    out: dict = {}
    for name, call, key in (("cors", s3.get_bucket_cors, "CORSRules"),
                            ("lifecycle", s3.get_bucket_lifecycle_configuration, "Rules")):
        try:
            out[name] = call(Bucket=bucket).get(key, [])
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            out[name] = [] if code in ("NoSuchCORSConfiguration", "NoSuchLifecycleConfiguration") else f"error {code}"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Set the R2 bucket's CORS and lifecycle rules.")
    parser.add_argument("--dry-run", action="store_true", help="show current and planned settings only")
    args = parser.parse_args(argv)

    env = load_env()
    bucket = env.get("R2_BUCKET") or "intellispeak-recordings"
    planned = {"cors": cors_rules(origins_from(env))["CORSRules"], "lifecycle": lifecycle_rules()["Rules"]}
    s3 = client(env)

    print(f"bucket: {bucket}")
    print("current:", json.dumps(current(s3, bucket), indent=2, default=str))
    print("planned:", json.dumps(planned, indent=2))
    if args.dry_run:
        return 0

    s3.put_bucket_cors(Bucket=bucket, CORSConfiguration=cors_rules(origins_from(env)))
    s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration=lifecycle_rules())
    after = current(s3, bucket)
    print("read back:", json.dumps(after, indent=2, default=str))

    cors_ok = bool(after["cors"]) and isinstance(after["cors"], list) and all(
        sorted(after["cors"][0].get(k, [])) == sorted(planned["cors"][0][k])
        for k in ("AllowedOrigins", "AllowedMethods", "AllowedHeaders", "ExposeHeaders"))
    rules = after["lifecycle"] if isinstance(after["lifecycle"], list) else []
    life_ok = any(r.get("Expiration", {}).get("Days") == LIFECYCLE_DAYS and r.get("Status") == "Enabled"
                  for r in rules)
    print(f"cors {'ok' if cors_ok else 'MISMATCH'}, lifecycle {'ok' if life_ok else 'MISMATCH'}")
    return 0 if cors_ok and life_ok else 1


if __name__ == "__main__":
    sys.exit(main())
