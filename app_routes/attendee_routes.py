"""Registration, dashboard and payment for conference attendees."""
import re
from decimal import Decimal
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from app_routes.payment_reports import store_payment_report, validate_payment_report
from app_routes.schemas import RegisterForm, clean_name, validate
from app_routes.service import now, payment_settings, site_flag
from app_routes.utils import flash_response, flash_text, render, render_msg
from auth import COOKIE_OPTS, home_for_role, require_role, user_from_request, hash_password
from db import insert, one, update
from otp import latest_otp_payload, send_otp, verify_otp
from ratelimit import limiter

router = APIRouter(prefix="/attend")
ATTENDEE = require_role("attendee")
ATTENDEE_FEE = 6000
OTP_PURPOSE = "attendee_registration"
OTP_COOKIE = "attendee_registration"
OTP_COOKIE_OPTIONS = {**COOKIE_OPTS, "path": "/attend/register", "max_age": 1800}


def _profile(name: str, institution: str) -> dict:
    name = clean_name(name, "full name")
    institution = clean_name(institution, "academia / industry name")
    if len(name) > 120 or len(institution) > 200 or not name.isprintable() or not institution.isprintable():
        raise ValueError("Enter a name of up to 120 characters and an academia / industry name of up to 200 characters.")
    return {"name": name, "institution": institution}


def _signup_response(request, *, values=None, errors=None, otp_email=None, msg=None):
    return render_msg(request, "attendee/register.html", msg=msg, values=values or {},
                      errors=errors, otp_email=otp_email)


@router.get("/register")
def registration_page(request: Request):
    user = user_from_request(request)
    if user:
        return RedirectResponse(home_for_role(user), status_code=303)
    return _signup_response(request)


@router.post("/register")
@limiter.limit("10/minute")
def register(
    request: Request,
    name: str = Form(""),
    institution: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    confirm: str = Form(""),
    agree: str = Form(""),
):
    user = user_from_request(request)
    if user:
        return RedirectResponse(home_for_role(user), status_code=303)
    if not site_flag("attendee_registration_open"):
        return _signup_response(request)
    values = {"name": name, "institution": institution, "email": email, "agree": agree}
    form, errors = validate(RegisterForm, {**values, "password": password, "confirm": confirm})
    if errors:
        return _signup_response(request, values=values, errors=errors)
    try:
        profile = _profile(form.name, institution)
    except ValueError as exc:
        return _signup_response(request, values=values, errors=[str(exc)])
    if one("users", email=form.email):
        return _signup_response(request, values=values, errors=["This email already has an account. Sign in or use a different email address."])
    browser_token = token_urlsafe(32)
    payload = {**profile, "email": form.email, "password_hash": hash_password(form.password), "browser_token": browser_token}
    if not send_otp(form.email, OTP_PURPOSE, payload=payload, log_code=False, enforce_cooldown=True):
        return _signup_response(request, values=values, errors=["Wait a moment before requesting another code."])
    response = _signup_response(request, otp_email=form.email, msg="otp_sent")
    response.set_cookie(OTP_COOKIE, browser_token, **OTP_COOKIE_OPTIONS)
    return response


@router.post("/register/verify")
@limiter.limit("20/minute")
def verify_registration(
    request: Request,
    email: str = Form(""),
    code: str = Form(""),
    action: str = Form("verify"),
):
    user = user_from_request(request)
    if user:
        return RedirectResponse(home_for_role(user), status_code=303)
    if not site_flag("attendee_registration_open"):
        return _signup_response(request)
    email = email.strip().lower()
    browser_token = request.cookies.get(OTP_COOKIE)
    payload = latest_otp_payload(email, OTP_PURPOSE)
    if not browser_token or payload.get("browser_token") != browser_token:
        return _signup_response(request, errors=["Start your attendee registration again to request a new code."])
    if action == "resend":
        if not send_otp(email, OTP_PURPOSE, payload=payload, log_code=False, enforce_cooldown=True):
            return _signup_response(request, otp_email=email, errors=["Wait a moment before requesting another code."])
        response = _signup_response(request, otp_email=email, msg="otp_sent")
        response.set_cookie(OTP_COOKIE, browser_token, **OTP_COOKIE_OPTIONS)
        return response
    if not re.fullmatch(r"[0-9]{6}", code.strip()):
        return _signup_response(request, otp_email=email, errors=["Enter the six-digit code from your email."])
    ok, err, payload = verify_otp(email, OTP_PURPOSE, code, browser_token=browser_token)
    if not ok:
        return _signup_response(request, otp_email=email, errors=[flash_text(err)["error"]])
    account = insert(
        "users", {
            "name": payload["name"], "institution": payload["institution"], "email": email,
            "password_hash": payload["password_hash"], "role": "attendee", "active": True,
            "created_at": now(), "attendee_revision": 0,
        }, prefix="u", unique_field="email",
    )
    response = flash_response("/logininfrasure", "registered" if account else "attendee_account_exists")
    response.delete_cookie(OTP_COOKIE, path=OTP_COOKIE_OPTIONS["path"],
                           secure=OTP_COOKIE_OPTIONS["secure"], httponly=True, samesite="lax")
    return response


def _dashboard(request, user, *, errors=None, values=None):
    url, pdf = payment_settings() if user.get("attendee_verified_at") and not user.get("payment_report") else ("", None)
    return render_msg(request, "attendee/dashboard.html", msg=request.query_params.get("msg"),
                      user=user, amount=ATTENDEE_FEE, payment_ready=bool(url and pdf),
                      errors=errors, values=values or user)


@router.get("/dashboard")
def dashboard(request: Request, user: dict = Depends(ATTENDEE)):
    return _dashboard(request, user)


@router.post("/profile")
def edit_profile(request: Request, name: str = Form(""), institution: str = Form(""),
                 user: dict = Depends(ATTENDEE)):
    if user.get("attendee_verified_at"):
        return flash_response("/attend/dashboard", "attendee_profile_locked")
    try:
        fields = _profile(name, institution)
    except ValueError as exc:
        return _dashboard(request, user, errors=[str(exc)], values={"name": name, "institution": institution})
    revision = user["attendee_revision"]
    saved = update("users", user["id"], {**fields, "attendee_revision": revision + 1},
                   where=lambda row: not row.get("attendee_verified_at") and row.get("attendee_revision") == revision)
    return flash_response("/attend/dashboard", "attendee_profile_updated" if saved else "attendee_profile_changed")


def _payment_gate(user: dict):
    if not user.get("attendee_verified_at"):
        return None, flash_response("/attend/dashboard", "attendee_verify_required")
    if user.get("payment_report"):
        return None, flash_response("/attend/dashboard", "payment_locked")
    url, pdf = payment_settings()
    if not url or not pdf:
        return None, flash_response("/attend/dashboard", "payment_unavailable")
    return (url, pdf), None


def _report_page(request, url, **extra):
    return render(request, "student/payment_report.html", attendee_payment=True,
                  payment_base="/attend", payment_url=url, unit={"currency": "INR"},
                  total_value=ATTENDEE_FEE, **extra)


@router.get("/payment")
def payment_page(request: Request, user: dict = Depends(ATTENDEE)):
    settings, redirect = _payment_gate(user)
    return redirect if redirect else _report_page(request, settings[0])


@router.get("/payment/instructions.pdf")
def instructions(user: dict = Depends(ATTENDEE)):
    settings, redirect = _payment_gate(user)
    if redirect:
        return redirect
    return FileResponse(settings[1], media_type="application/pdf", filename="payment-instructions.pdf",
                        content_disposition_type="inline")


@router.post("/payment/report")
def report_payment(
    request: Request,
    user: dict = Depends(ATTENDEE),
    reference: str = Form(""),
    paid_on: str = Form(""),
    amount: str = Form(""),
    screenshot: UploadFile | None = File(None),
):
    settings, redirect = _payment_gate(user)
    if redirect:
        return redirect
    values, errors, payment_date, proof, extension = validate_payment_report(reference, paid_on, amount, screenshot)
    if errors:
        return _report_page(request, settings[0], values=values, errors=errors)
    if Decimal(values["amount"]) != ATTENDEE_FEE:
        return _report_page(request, settings[0], values=values, errors=["Enter the exact attendee fee of ₹6,000."])
    filename = f"{uuid4().hex}.{extension}"
    report = {
        "screenshot": filename, "status": "pending", "reference": values["reference"],
        "paid_on": payment_date.isoformat(), "amount": f"{ATTENDEE_FEE:.2f}",
        "currency": "INR", "expected_amount": ATTENDEE_FEE, "submitted_at": now(),
    }
    saved = store_payment_report(
        filename, proof,
        lambda: update("users", user["id"], {"payment_report": report},
                       where=lambda row: row.get("attendee_verified_at") and row.get("active", True)
                       and not row.get("payment_report")),
    )
    return flash_response("/attend/dashboard", "payment_reported" if saved else "payment_locked")
