#!/usr/bin/env python3
"""CLI: check the configured Moolre credentials against the live provider.

Reads the wallet status. With ``--push-payment PHONE`` it also sends a real
payment prompt for GHS 1.00 to that phone. Nothing is sent to the provider
unless ``--yes-call-provider`` is passed.

    cd backend && python scripts/check_moolre.py --yes-call-provider
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from pprint import pprint

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.moolre_service import MoolreService

EXIT_NOT_CONFIRMED = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check Moolre credentials against the live provider")
    parser.add_argument(
        "--yes-call-provider",
        action="store_true",
        help="Required: confirms that this contacts the provider set in backend/.env",
    )
    parser.add_argument(
        "--push-payment",
        metavar="PHONE",
        help="Also send a real GHS 1.00 payment prompt to this phone",
    )
    parser.add_argument("--channel", default="13", help="13=MTN (default), 6=Telecel, 7=AT")
    return parser


async def check(phone: str | None, channel: str) -> bool:
    moolre = MoolreService()
    print(f"API URL: {moolre.settings.moolre_api_url}")

    status = await moolre.account_status()
    pprint(status)
    if not phone or not status["success"]:
        return status["success"]

    payment = {"payer_phone": phone, "amount": 1.00, "channel": channel, "reference": "Test Payment Push"}
    result = await moolre.initiate_payment(**payment)
    pprint(result)
    if result.get("verification_required"):
        otp = input("Enter the OTP received on the phone: ")
        result = await moolre.initiate_payment(**payment, external_ref=result.get("external_ref"), otpcode=otp)
        pprint(result)
    return bool(result.get("success"))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.yes_call_provider:
        print("Refusing to contact the live provider without --yes-call-provider.", file=sys.stderr)
        return EXIT_NOT_CONFIRMED
    return 0 if asyncio.run(check(args.push_payment, args.channel)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
