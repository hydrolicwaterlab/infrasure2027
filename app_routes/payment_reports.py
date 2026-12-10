"""Validation and private storage shared by both payment-report flows."""
import re
from datetime import date
from decimal import Decimal

from fastapi import UploadFile

from app_routes.service import MAX_PAYMENT_SCREENSHOT_BYTES, PAYMENT_SCREENSHOT_DIR


def validate_payment_report(reference: str, paid_on: str, amount: str, screenshot: UploadFile | None):
    payment_date = None
    reference, amount = reference.strip(), amount.strip()
    values = {"reference": reference, "paid_on": paid_on, "amount": amount}
    errors = []
    if not reference or len(reference) > 120 or not reference.isprintable():
        errors.append("Enter a transaction reference of up to 120 characters.")
    try:
        payment_date = date.fromisoformat(paid_on)
        if payment_date > date.today():
            raise ValueError
    except ValueError:
        errors.append("Enter a valid payment date that is today or earlier.")
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", amount) or Decimal(amount) <= 0:
        errors.append("Enter the amount paid, using up to two decimal places.")
    proof = screenshot.file.read(MAX_PAYMENT_SCREENSHOT_BYTES + 1) if screenshot and screenshot.filename else b""
    extension = ""
    if not proof:
        errors.append("Upload a screenshot showing the payment confirmation.")
    elif len(proof) > MAX_PAYMENT_SCREENSHOT_BYTES:
        errors.append("The payment screenshot must be 5 MB or smaller.")
    elif proof.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and proof.endswith(b"IEND\xaeB`\x82"):
        extension = "png"
    elif proof.startswith(b"\xff\xd8\xff") and proof.endswith(b"\xff\xd9"):
        extension = "jpg"
    else:
        errors.append("Upload the payment screenshot as a PNG or JPEG image.")
    return values, errors, payment_date, proof, extension


def store_payment_report(filename, proof, record_report):
    path = PAYMENT_SCREENSHOT_DIR / filename
    saved = None
    try:
        PAYMENT_SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(proof)
        saved = record_report()
    finally:
        if saved is None:
            path.unlink(missing_ok=True)
    return saved
