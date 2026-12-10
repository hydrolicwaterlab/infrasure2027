"""Master admin routes — god view: stats, users, incharges, submissions, registrations, announcements, faqs."""
import csv
import io
import os
from tempfile import NamedTemporaryFile
from threading import Lock
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response

from app_routes.attendee_routes import ATTENDEE_FEE
from app_routes.schemas import AnnouncementForm, FaqCategoryForm, FaqForm, InchargeForm, PasswordForm, clean_themes, validate
from app_routes.service import (
    PAYMENT_PDF,
    SITE_FLAG_HINTS,
    SITE_FLAG_LABELS,
    announcements_list,
    apply_registration_action,
    create_announcement,
    create_category,
    create_faq,
    create_incharge,
    create_reviewer,
    decorated_subs,
    delete_announcement,
    delete_category,
    delete_faq,
    ensure_default_categories,
    faq_categories,
    faqs_list,
    filter_submissions,
    find_user,
    find_registration,
    matches_search,
    now,
    payment_eligible,
    payment_settings,
    payment_screenshot_path,
    delete_user_and_data,
    rename_category,
    reset_user_password,
    reviewers_list,
    scoped_submissions,
    set_incharge_themes,
    set_presentation_format,
    set_reviewer_themes,
    set_site_flag,
    site_state,
    split_paper_stages,
    students_map,
    submission_actions,
    toggle_announcement,
    toggle_user_active,
    update_announcement,
    update_faq,
    valid_payment_url,
)
from app_routes.utils import flash_response, render_msg
from auth import require_role
from db import insert, load, one, update
from otp import send_credentials_email
from site_config import SITE_CONFIG

router = APIRouter(prefix="/admin")

ADMIN = require_role("master_admin")


def _stats() -> dict:
    users = load("users")
    subs = load("submissions")
    regs = load("registrations")
    students = [u for u in users if u["role"] == "student"]
    incharges = [u for u in users if u["role"] == "theme_incharge"]
    reviewers = [u for u in users if u["role"] == "reviewer"]
    return {
        "users": len(users),
        "students": len(students),
        "incharges": len(incharges),
        "reviewers": len(reviewers),
        "submissions": len(subs),
        "submitted": sum(1 for s in subs if s.get("status") == "submitted"),
        "under_review": sum(1 for s in subs if s.get("status") == "under_review"),
        "feedback_released": sum(1 for s in subs if s.get("status") == "feedback_released"),
        "round2_submitted": sum(1 for s in subs if s.get("status") == "round2_submitted"),
        "selected": sum(1 for s in subs if s.get("status") == "selected"),
        "not_selected": sum(1 for s in subs if s.get("status") == "not_selected"),
        "presenting": sum(1 for s in subs if s.get("status") == "selected" and s.get("presenting")),
        "formats_chosen": sum(1 for s in subs if s.get("status") == "selected" and s.get("presentation_format") in ("ppt", "poster")),
        "full_papers": sum(1 for s in subs if s.get("paper_type") == "full_paper"),
        "extended_abstracts": sum(1 for s in subs if s.get("paper_type") == "extended_abstract"),
        "registrations": len(regs),
        "reg_pending": sum(1 for r in regs if r["status"] == "pending"),
        "reg_approved": sum(1 for r in regs if r["status"] == "approved"),
        "fees_paid": sum(1 for r in regs if r.get("fee_paid")),
        "per_theme": [
            {
                "label": t["label"],
                "name": t["name"],
                "count": sum(1 for s in subs if s["theme"] == t["label"]),
            }
            for t in SITE_CONFIG["themes"]
        ],
    }


def _submit_actions():
    return lambda s: submission_actions(None, s)


@router.get("/dashboard")
def dashboard(request: Request, user: dict = Depends(ADMIN)):
    return render_msg(
        request,
        "admin/dashboard.html",
        msg=request.query_params.get("msg"),
        user=user,
        stats=_stats(),
    )


# ---------- phase controls ----------

@router.get("/controls")
def controls(request: Request, user: dict = Depends(ADMIN)):
    return render_msg(
        request,
        "admin/controls.html",
        msg=request.query_params.get("msg"),
        user=user,
        state=site_state(),
        labels=SITE_FLAG_LABELS,
        hints=SITE_FLAG_HINTS,
    )


@router.post("/controls/{flag}/toggle")
def control_toggle(request: Request, flag: str, user: dict = Depends(ADMIN)):
    _, err = set_site_flag(flag, user)
    return flash_response("/admin/controls", err or "control_toggled")


# ---------- submissions ----------

STAGE_KEYS = ("feedback", "round2", "final", "decided")
STAGE_LABELS = {
    "feedback": "Awaiting feedback",
    "round2": "Awaiting final submission",
    "final": "Awaiting final decision",
    "decided": "Decided",
}


def _filtered_stage_subs(user: dict, theme: str, status: str, paper_type: str, q: str, tab: str):
    """Apply the submissions filters and return (stage_key, rows) for the active tab."""
    subs = filter_submissions(scoped_submissions(user), theme, status, paper_type, q)
    stages = dict(zip(STAGE_KEYS, split_paper_stages(subs)))
    key = tab if tab in STAGE_KEYS else "feedback"
    return key, stages[key]


@router.get("/submissions")
def submissions(
    request: Request,
    user: dict = Depends(ADMIN),
    theme: str = "",
    status: str = "",
    type: str = "",
    q: str = "",
    tab: str = "",
):
    subs = filter_submissions(scoped_submissions(user), theme, status, type, q)
    feedback_subs, round2_subs, final_subs, done_subs = split_paper_stages(subs)
    feedback_subs = decorated_subs(feedback_subs, students_map(), _submit_actions())
    round2_subs = decorated_subs(round2_subs, students_map(), _submit_actions())
    final_subs = decorated_subs(final_subs, students_map(), _submit_actions())
    done_subs = decorated_subs(done_subs, students_map(), _submit_actions())
    active_tab = tab if tab in ("feedback", "round2", "final", "decided") else "feedback"
    return render_msg(
        request,
        "admin/submissions.html",
        msg=request.query_params.get("msg"),
        user=user,
        feedback_subs=feedback_subs,
        round2_subs=round2_subs,
        final_subs=final_subs,
        done_subs=done_subs,
        themes=SITE_CONFIG["themes"],
        filters={"theme": theme, "status": status, "type": type, "q": q},
        active_tab=active_tab,
        q=q,
        students=students_map(),
        regs={r.get("user_id"): r for r in load("registrations") if r.get("user_id")},
    )


def _csv_cell(value):
    """Keep user-entered text from being interpreted as a spreadsheet formula."""
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                   or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))):
        return "'" + value
    return value


@router.get("/submissions/export")
def submissions_export(
    user: dict = Depends(ADMIN),
    theme: str = "",
    status: str = "",
    type: str = "",
    q: str = "",
    tab: str = "",
):
    """Download the active tab's filtered submissions as a CSV file."""
    stage, rows = _filtered_stage_subs(user, theme, status, type, q, tab)
    students = students_map()
    regs = {r.get("user_id"): r for r in load("registrations") if r.get("user_id")}

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Submission ID", "Stage", "Status", "Paper type", "Theme", "Theme name", "Title",
        "Student name", "Student email", "Student phone", "Participant category",
        "Institute / Company", "Department", "Country", "Reviewer", "Version",
        "Submitted at", "Final submission at", "PDF file", "PDF size (MB)", "Authors",
        "Feedback", "Feedback at", "Decision comment", "Decided at", "Presenting",
        "Presentation format", "Registration status", "Fee paid",
    ])
    for s in rows:
        st = students.get(s.get("user_id")) or {}
        reg = regs.get(s.get("user_id")) or {}
        authors = "; ".join(
            " — ".join(part for part in (a.get("name"), a.get("designation"), a.get("affiliation"), a.get("email")) if part)
            for a in (s.get("authors") or [])
        )
        cells = [
            s.get("id", ""),
            STAGE_LABELS[stage],
            s.get("status", ""),
            s.get("paper_type", ""),
            s.get("theme", ""),
            next((t["name"] for t in SITE_CONFIG["themes"] if t["label"] == s.get("theme")), ""),
            s.get("title", ""),
            st.get("name", ""),
            st.get("email", ""),
            reg.get("phone", ""),
            reg.get("participant_category", ""),
            reg.get("institute_name") or reg.get("company_name") or "",
            reg.get("department", ""),
            reg.get("institute_country") or reg.get("company_country") or "",
            (students.get(s.get("reviewer_id")) or {}).get("name", ""),
            s.get("version") or 1,
            s.get("created_at", ""),
            s.get("round2_submitted_at", ""),
            s.get("pdf_name", ""),
            round((s.get("pdf_size") or 0) / 1048576, 2) if s.get("pdf_size") else "",
            authors,
            s.get("feedback", ""),
            s.get("feedback_at", ""),
            s.get("decision_comment", ""),
            s.get("decided_at", ""),
            "Yes" if s.get("presenting") else "No",
            s.get("presentation_format", ""),
            reg.get("status", ""),
            "Yes" if reg.get("fee_paid") else "No",
        ]
        writer.writerow(_csv_cell(cell) for cell in cells)

    filename = f"infrasure-submissions-{stage}-{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/submissions/{sid}/format")
def submission_format(
    request: Request,
    sid: str,
    user: dict = Depends(ADMIN),
    presentation_format: str = Form(""),
):
    _, err = set_presentation_format(sid, presentation_format)
    if err == "bad_format":
        return flash_response(f"/incharge/submission/{sid}", "bad_format")
    if err:
        return flash_response("/admin/submissions", err)
    return flash_response(f"/incharge/submission/{sid}", "presentation_format_saved")


# ---------- payment settings and reports ----------

_PAYMENT_SETTINGS_LOCK = Lock()
_MAX_PAYMENT_PDF_BYTES = 10 * 1024 * 1024

@router.get("/payments")
def payments(request: Request, user: dict = Depends(ADMIN), q: str = "", participant: str = ""):
    q = q.strip()
    registrations = load("registrations")
    participant_registration = None
    if participant:
        registrations = [r for r in registrations if r.get("user_id") == participant]
        participant_registration = next(iter(registrations), None)
    reports = sorted(
        (r for r in registrations
         if r.get("payment_report")
         and matches_search(q, r.get("full_name"), r.get("email"), r["payment_report"].get("reference"))),
        key=lambda r: r["payment_report"]["submitted_at"], reverse=True,
    )
    admins = {u["id"]: u["name"] for u in load("users") if u["role"] == "master_admin"}
    url, pdf = payment_settings()
    return render_msg(request, "admin/payments.html", user=user, reports=reports, admins=admins, q=q,
                      payment_url=url, has_payment_pdf=pdf is not None, participant=participant,
                      participant_registration=participant_registration)


@router.get("/payments/instructions.pdf")
def view_payment_instructions(user: dict = Depends(ADMIN)):
    _, pdf = payment_settings()
    if pdf is None:
        return flash_response("/admin/payments", "payment_pdf_missing")
    return FileResponse(pdf, media_type="application/pdf", filename="payment-instructions.pdf",
                        content_disposition_type="inline", headers={"Cache-Control": "no-store"})


@router.post("/payments/settings")
def save_payment_settings(
    user: dict = Depends(ADMIN),
    portal_url: str = Form(""),
    instructions: UploadFile | None = File(None),
):
    portal_url = portal_url.strip()
    if not valid_payment_url(portal_url):
        return flash_response("/admin/payments", "payment_invalid_url")
    content = None
    if instructions and instructions.filename:
        content = instructions.file.read(_MAX_PAYMENT_PDF_BYTES + 1)
        if (len(content) > _MAX_PAYMENT_PDF_BYTES or not content.startswith(b"%PDF-")
                or not content.rstrip().endswith(b"%%EOF")):
            return flash_response("/admin/payments", "payment_invalid_pdf")

    with _PAYMENT_SETTINGS_LOCK:
        _, current_pdf = payment_settings()
        if content is None and current_pdf is None:
            return flash_response("/admin/payments", "payment_pdf_missing")
        if content is not None:
            with NamedTemporaryFile(dir=PAYMENT_PDF.parent, suffix=".tmp", delete=False) as temp:
                try:
                    temp.write(content)
                    temp.close()
                    os.replace(temp.name, PAYMENT_PDF)
                finally:
                    if os.path.exists(temp.name):
                        os.unlink(temp.name)
        fields = {"portal_url": portal_url, "updated_by": user["id"], "updated_at": now()}
        if update("site_state", "payment_settings", fields) is None:
            insert("site_state", {"id": "payment_settings", **fields}, prefix="x")
    return flash_response("/admin/payments", "payment_settings_saved")


@router.get("/payments/{rid}/screenshot")
def view_payment_screenshot(rid: str, user: dict = Depends(ADMIN)):
    reg = find_registration(rid)
    path = payment_screenshot_path((reg or {}).get("payment_report") or {})
    if path is None or not path.is_file():
        return Response(status_code=404)
    suffix = path.suffix
    return FileResponse(path, media_type="image/png" if suffix == ".png" else "image/jpeg",
                        filename=f"payment-screenshot{suffix}", content_disposition_type="inline",
                        headers={"Cache-Control": "no-store"})


@router.post("/payments/{rid}/approve")
def approve_payment(rid: str, user: dict = Depends(ADMIN)):
    reg = find_registration(rid)
    report = (reg or {}).get("payment_report") or {}
    if not payment_eligible(reg) or report.get("status") != "pending":
        return flash_response("/admin/payments", "payment_not_pending")
    approved = {**report, "status": "approved", "approved_by": user["id"], "approved_at": now()}
    saved = update("registrations", rid, {"payment_report": approved, "fee_paid": True},
                   where=lambda row: payment_eligible(row) and not row.get("fee_paid")
                   and row.get("payment_report") == report)
    return flash_response("/admin/payments", "payment_approved" if saved else "payment_not_pending")


# ---------- registrations ----------
@router.post("/submissions/registrations/{rid}/approve")
def approve_submission_registration(
    rid: str,
    user: dict = Depends(ADMIN),
    theme: str = "",
    status: str = "",
    type: str = "",
    q: str = "",
    tab: str = "",
):
    _, err = apply_registration_action(rid, "approve")
    return flash_response(
        "/admin/submissions", err or "reg_updated",
        theme=theme, status=status, type=type, q=q, tab=tab,
    )


@router.get("/registrations")
def registrations(request: Request, user: dict = Depends(ADMIN), q: str = ""):
    regs = sorted(load("registrations"), key=lambda r: r.get("created_at", ""), reverse=True)
    if q.strip():
        regs = [r for r in regs if matches_search(
            q, r.get("full_name"), r.get("email"), r.get("institute_email"), r.get("company_email"))]
    return render_msg(request, "admin/registrations.html", user=user, regs=regs, q=q)


@router.post("/registrations/{rid}/set")
def registration_set(request: Request, rid: str, user: dict = Depends(ADMIN), action: str = Form("")):
    reg, err = apply_registration_action(rid, action)
    if err:
        return flash_response("/admin/registrations", err)
    return flash_response("/admin/registrations", "reg_updated")


@router.post("/registrations/{rid}/delete")
def registration_delete(request: Request, rid: str, user: dict = Depends(ADMIN)):
    reg = find_registration(rid)
    if not reg:
        return flash_response("/admin/registrations", "registration_not_found")
    uid = reg.get("user_id")
    if not uid:
        return flash_response("/admin/registrations", "user_not_found")
    _, err = delete_user_and_data(uid, user)
    return flash_response("/admin/registrations", err or "user_deleted")


# ---------- attendees ----------

@router.get("/attendees")
def attendees(request: Request, user: dict = Depends(ADMIN), uid: str = "", q: str = ""):
    return _attendees_page(request, uid=uid, msg=request.query_params.get("msg"), q=q)


def _attendees_page(request: Request, uid: str = "", msg=None, reset_errors=None, q: str = ""):
    people = sorted(
        (row for row in load("users") if row.get("role") == "attendee"),
        key=lambda row: row.get("created_at", ""), reverse=True,
    )
    selected = next((row for row in people if row["id"] == uid), None)
    q = q.strip()
    if q:
        people = [row for row in people if matches_search(q, row.get("name"), row.get("email"))]
    return render_msg(request, "admin/attendees.html", msg=msg, attendees=people,
                      selected=selected, amount=ATTENDEE_FEE, reset_errors=reset_errors, q=q)


@router.post("/attendees/{uid}/verify")
def verify_attendee(uid: str, revision: int = Form(...), user: dict = Depends(ADMIN), q: str = ""):
    saved = update(
        "users", uid, {"attendee_verified_at": now(), "attendee_verified_by": user["id"]},
        where=lambda row: row.get("role") == "attendee" and row.get("active", True)
        and not row.get("attendee_verified_at") and row.get("attendee_revision") == revision,
    )
    return flash_response("/admin/attendees", "attendee_verified" if saved else "attendee_verification_stale", q=q)


@router.get("/attendees/{uid}/payment/screenshot")
def attendee_payment_screenshot(uid: str, user: dict = Depends(ADMIN)):
    attendee = one("users", id=uid, role="attendee")
    path = payment_screenshot_path((attendee or {}).get("payment_report") or {})
    if path is None or not path.is_file():
        return Response(status_code=404)
    suffix = path.suffix
    return FileResponse(path, media_type="image/png" if suffix == ".png" else "image/jpeg",
                        filename=f"payment-screenshot{suffix}", content_disposition_type="inline")


@router.post("/attendees/{uid}/payment/approve")
def approve_attendee_payment(uid: str, user: dict = Depends(ADMIN), q: str = ""):
    attendee = one("users", id=uid, role="attendee")
    report = (attendee or {}).get("payment_report") or {}
    if report.get("status") != "pending":
        return flash_response("/admin/attendees", "payment_not_pending", uid=uid, q=q)
    approved = {**report, "status": "approved", "approved_by": user["id"], "approved_at": now()}
    saved = update("users", uid, {"payment_report": approved},
                   where=lambda row: row.get("role") == "attendee" and row.get("attendee_verified_at")
                   and row.get("payment_report") == report)
    return flash_response("/admin/attendees", "payment_approved" if saved else "payment_not_pending", uid=uid, q=q)


# ---------- users ----------

@router.get("/users")
def users(request: Request, user: dict = Depends(ADMIN), q: str = ""):
    return _users_page(request, msg=request.query_params.get("msg"), q=q)


def _users_page(request: Request, msg=None, errors=None, active_reset=None, q: str = ""):
    # allow q from query param or explicitly passed
    if not q:
        q = request.query_params.get("q", "")
    people = sorted((u for u in load("users") if u.get("role") != "attendee"),
                    key=lambda u: u.get("created_at", ""))
    if q.strip():
        people = [u for u in people if matches_search(q, u.get("name"), u.get("email"))]
    return render_msg(
        request,
        "admin/users.html",
        msg=msg,
        people=people,
        errors=errors,
        active_reset=active_reset,
        q=q,
    )


@router.post("/users/{uid}/toggle")
def user_toggle(request: Request, uid: str, user: dict = Depends(ADMIN)):
    _, err = toggle_user_active(uid, user)
    return flash_response("/admin/users", err or "user_toggled")


@router.post("/users/{uid}/password")
def user_password(
    request: Request,
    uid: str,
    user: dict = Depends(ADMIN),
    password: str = Form(""),
):
    form, errors = validate(PasswordForm, {"password": password})
    if errors:
        target = find_user(uid)
        if target and target.get("role") == "attendee":
            return _attendees_page(request, uid=uid, reset_errors=errors)
        return _users_page(request, errors=errors, active_reset=uid)
    target, err = reset_user_password(uid, password)
    if err:
        return flash_response("/admin/users", err)
    if target.get("role") == "attendee":
        return flash_response("/admin/attendees", "password_reset", uid=uid)
    return flash_response("/admin/users", "password_reset")


@router.post("/users/{uid}/delete")
def user_delete(request: Request, uid: str, user: dict = Depends(ADMIN)):
    target, err = delete_user_and_data(uid, user)
    page = "/admin/attendees" if target and target.get("role") == "attendee" else "/admin/users"
    return flash_response(page, err or "user_deleted")


# ---------- incharges ----------

def _incharges_page(request: Request, msg=None, values=None, errors=None):
    incharges = [u for u in load("users") if u["role"] == "theme_incharge"]
    return render_msg(
        request,
        "admin/incharges.html",
        msg=msg,
        incharges=incharges,
        themes=SITE_CONFIG["themes"],
        values=values or {},
        errors=errors,
    )


@router.get("/incharges")
def incharges(request: Request, user: dict = Depends(ADMIN)):
    return _incharges_page(request, msg=request.query_params.get("msg"))


@router.post("/incharges/create")
def incharge_create(
    request: Request,
    user: dict = Depends(ADMIN),
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    themes: list[str] = Form([]),
):
    data = {"name": name, "email": email, "password": password, "themes": themes}
    form, errors = validate(InchargeForm, data)
    if not errors and one("users", email=form.email):
        errors = ["This email is already in use."]
    if errors:
        return _incharges_page(request, values=data, errors=errors)
    create_incharge(form.name, form.email, form.password, form.themes)
    send_credentials_email(form.name, form.email, form.password, "Theme Incharge")
    return flash_response("/admin/incharges", "incharge_created")


@router.post("/incharges/{uid}/themes")
def incharge_themes(
    request: Request,
    uid: str,
    user: dict = Depends(ADMIN),
    themes: list[str] = Form([]),
):
    target = find_user(uid)
    if not target or target["role"] != "theme_incharge":
        return flash_response("/admin/incharges", "user_not_found")
    try:
        ordered = clean_themes(themes)
    except ValueError:
        return flash_response("/admin/incharges", "incharge_themes_required")
    set_incharge_themes(uid, ordered)
    return flash_response("/admin/incharges", "incharge_themes_updated")


# ---------- reviewers ----------

def _reviewers_page(request: Request, msg=None, values=None, errors=None, q: str = ""):
    if not q:
        q = request.query_params.get("q", "")
    reviewers = reviewers_list()
    if q.strip():
        reviewers = [r for r in reviewers if matches_search(q, r.get("name"), r.get("email"))]
    return render_msg(
        request,
        "admin/reviewers.html",
        msg=msg,
        reviewers=reviewers,
        themes=SITE_CONFIG["themes"],
        values=values or {},
        errors=errors,
        q=q,
    )


@router.get("/reviewers")
def reviewers(request: Request, user: dict = Depends(ADMIN), q: str = ""):
    return _reviewers_page(request, msg=request.query_params.get("msg"), q=q)


@router.post("/reviewers/create")
def reviewer_create(
    request: Request,
    user: dict = Depends(ADMIN),
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    themes: list[str] = Form([]),
):
    data = {"name": name, "email": email, "password": password, "themes": themes}
    form, errors = validate(InchargeForm, data)
    if not errors and one("users", email=form.email):
        errors = ["This email is already in use."]
    if errors:
        return _reviewers_page(request, values=data, errors=errors)
    create_reviewer(form.name, form.email, form.password, form.themes, created_by=user["id"])
    send_credentials_email(form.name, form.email, form.password, "Reviewer")
    return flash_response("/admin/reviewers", "reviewer_created")


@router.post("/reviewers/{uid}/themes")
def reviewer_themes(
    request: Request,
    uid: str,
    user: dict = Depends(ADMIN),
    themes: list[str] = Form([]),
):
    target = find_user(uid)
    if not target or target["role"] != "reviewer":
        return flash_response("/admin/reviewers", "user_not_found")
    try:
        ordered = clean_themes(themes)
    except ValueError:
        return flash_response("/admin/reviewers", "incharge_themes_required")
    set_reviewer_themes(uid, ordered)
    return flash_response("/admin/reviewers", "reviewer_themes_updated")


# ---------- announcements ----------

@router.get("/announcements")
def announcements(request: Request, user: dict = Depends(ADMIN)):
    return _render_announcements(request, msg=request.query_params.get("msg"))


def _render_announcements(request, msg=None, values=None, errors=None):
    entries = announcements_list()
    return render_msg(
        request,
        "admin/announcements.html",
        msg=msg,
        entries=entries,
        values=values or {},
        errors=errors,
    )


@router.post("/announcements/create")
def announcement_create(
    request: Request,
    user: dict = Depends(ADMIN),
    title: str = Form(""),
    body: str = Form(""),
):
    data = {"title": title, "body": body}
    form, errors = validate(AnnouncementForm, data)
    if errors:
        return _render_announcements(request, values=data, errors=errors)
    create_announcement(form.title, form.body, user["id"])
    return flash_response("/admin/announcements", "announcement_created")


@router.post("/announcements/{aid}/edit")
def announcement_edit(
    request: Request,
    aid: str,
    user: dict = Depends(ADMIN),
    title: str = Form(""),
    body: str = Form(""),
):
    data = {"title": title, "body": body}
    form, errors = validate(AnnouncementForm, data)
    if errors:
        return _render_announcements(request, values={**data, "editing": aid}, errors=errors)
    _, err = update_announcement(aid, form.title, form.body)
    return flash_response("/admin/announcements", err or "announcement_updated")


@router.post("/announcements/{aid}/toggle")
def announcement_toggle(request: Request, aid: str, user: dict = Depends(ADMIN)):
    _, err = toggle_announcement(aid)
    return flash_response("/admin/announcements", err or "announcement_toggled")


@router.post("/announcements/{aid}/delete")
def announcement_delete(request: Request, aid: str, user: dict = Depends(ADMIN)):
    _, err = delete_announcement(aid)
    return flash_response("/admin/announcements", err or "announcement_deleted")


# ---------- FAQs ----------

@router.get("/faqs")
def faqs(request: Request, user: dict = Depends(ADMIN)):
    ensure_default_categories()
    return _render_faqs(request, msg=request.query_params.get("msg"))


def _render_faqs(request, msg=None, values=None, errors=None, editing=None, cat_editing=None):
    cats = faq_categories()
    entries = faqs_list()
    cat_map = {c["id"]: c["name"] for c in cats}
    return render_msg(
        request,
        "admin/faqs.html",
        msg=msg,
        categories=cats,
        entries=entries,
        cat_map=cat_map,
        values=values or {},
        errors=errors,
        editing=editing,
        cat_editing=cat_editing,
    )


@router.post("/faqs/categories/create")
def faq_category_create(
    request: Request,
    user: dict = Depends(ADMIN),
    name: str = Form(""),
):
    form, errors = validate(FaqCategoryForm, {"name": name})
    if errors:
        return _render_faqs(request, values={"cat": {"name": name}}, errors=errors)
    create_category(form.name)
    return flash_response("/admin/faqs", "faq_cat_created")


@router.post("/faqs/categories/{cid}/rename")
def faq_category_rename(
    request: Request,
    cid: str,
    user: dict = Depends(ADMIN),
    name: str = Form(""),
):
    form, errors = validate(FaqCategoryForm, {"name": name})
    if errors:
        return _render_faqs(request, cat_editing=cid, errors=errors)
    _, err = rename_category(cid, form.name)
    return flash_response("/admin/faqs", err or "faq_cat_renamed")


@router.post("/faqs/categories/{cid}/delete")
def faq_category_delete(request: Request, cid: str, user: dict = Depends(ADMIN)):
    _, err = delete_category(cid)
    return flash_response("/admin/faqs", err or "faq_cat_deleted")


@router.post("/faqs/create")
def faq_create(
    request: Request,
    user: dict = Depends(ADMIN),
    category_id: str = Form(""),
    question: str = Form(""),
    answer: str = Form(""),
    order: int = Form(0),
):
    data = {"category_id": category_id, "question": question, "answer": answer, "order": order}
    form, errors = validate(FaqForm, data)
    if errors:
        return _render_faqs(request, values={"faq": data}, errors=errors)
    create_faq(form.category_id, form.question, form.answer, form.order)
    return flash_response("/admin/faqs", "faq_created")


@router.post("/faqs/{fid}/edit")
def faq_edit(
    request: Request,
    fid: str,
    user: dict = Depends(ADMIN),
    category_id: str = Form(""),
    question: str = Form(""),
    answer: str = Form(""),
    order: int = Form(0),
):
    data = {"category_id": category_id, "question": question, "answer": answer, "order": order}
    form, errors = validate(FaqForm, data)
    if errors:
        return _render_faqs(request, values={**data, "editing": fid}, errors=errors)
    _, err = update_faq(fid, form.category_id, form.question, form.answer, form.order)
    return flash_response("/admin/faqs", err or "faq_updated")


@router.post("/faqs/{fid}/delete")
def faq_delete(request: Request, fid: str, user: dict = Depends(ADMIN)):
    _, err = delete_faq(fid)
    return flash_response("/admin/faqs", err or "faq_deleted")
