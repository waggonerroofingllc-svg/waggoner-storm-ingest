"""Optional: email the finished Property Storm History Report PDF to the staff member who ordered it. OFF by default.

Enabled only when ALL of these hold (otherwise nothing is sent and nothing is attempted):
  REPORT_EMAIL_ENABLED = true            (GitHub repository variable; unset/false = off)
  REPORT_EMAIL_FROM, REPORT_EMAIL_SMTP_USER, REPORT_EMAIL_SMTP_PASSWORD   (GitHub secrets: a Gmail app password for tyler@waggonerroofing.com)
Safety rails: the recipient must be a @waggonerroofing.com address (the staff member who ordered it) - never a carrier or customer; the sender must be
tyler@waggonerroofing.com; one attempt per job (claimed in the database first). This repo and its logs are PUBLIC: nothing here prints addresses,
names, claim numbers or recipients. Sending uses Gmail SMTP (smtp.gmail.com:465) with an app password - no paid service.
"""
import os, re, smtplib, ssl
from email.message import EmailMessage

ALLOWED_RECIPIENT_DOMAIN = "@waggonerroofing.com"
ALLOWED_SENDER = "tyler@waggonerroofing.com"
MAX_ATTACH_BYTES = 20 * 1024 * 1024

def _truthy(v): return str(v or "").strip().lower() in ("1", "true", "yes", "on")

def enabled(env=os.environ):
    return (_truthy(env.get("REPORT_EMAIL_ENABLED")) and bool(env.get("REPORT_EMAIL_SMTP_USER")) and bool(env.get("REPORT_EMAIL_SMTP_PASSWORD"))
            and (env.get("REPORT_EMAIL_FROM") or "").strip().lower() == ALLOWED_SENDER and (env.get("REPORT_EMAIL_SMTP_USER") or "").strip().lower() == ALLOWED_SENDER)

def subject_for(address, claim_number):
    s = "Property Storm History Report - " + (address or "property").strip()
    if claim_number and str(claim_number).strip(): s += " - Claim " + str(claim_number).strip()
    return re.sub(r"[\r\n]+", " ", s)[:200]

def body_for(name, address, claim_number):
    first = (name or "").strip().split(" ")[0] if name and name.strip() else ""
    lines = [f"Hi {first}," if first else "Hi,", "",
             f"The Property Storm History Report you ordered is attached as a PDF.", "",
             f"Property: {address or 'see report'}"]
    if claim_number and str(claim_number).strip(): lines.append(f"Claim number: {str(claim_number).strip()}")
    lines += ["", "It lists the hail and wind events recorded near the property over the last 3 years, from NOAA radar hail estimates, NWS warnings and Storm Prediction Center reports. It is a factual weather record only.", "",
              "This email went only to you. Nothing has been sent to a carrier or a homeowner. You can also open the report any time in the Storm Map under More > Reports.", "",
              "Waggoner Roofing & Restorations", "(832) 377-7109"]
    return "\n".join(lines)

def build_message(*, to, name, address, claim_number, pdf_bytes, filename, sender=ALLOWED_SENDER):
    if not to or not to.strip().lower().endswith(ALLOWED_RECIPIENT_DOMAIN): raise ValueError("recipient is not a staff address")
    if len(pdf_bytes) > MAX_ATTACH_BYTES: raise ValueError("PDF too large to attach")
    m = EmailMessage(); m["From"] = sender; m["To"] = to.strip(); m["Subject"] = subject_for(address, claim_number)
    m.set_content(body_for(name, address, claim_number))
    m.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=filename)
    return m

def send(msg, env=os.environ):
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=60) as s:
        s.login(env["REPORT_EMAIL_SMTP_USER"], env["REPORT_EMAIL_SMTP_PASSWORD"]); s.send_message(msg)

def email_job(conn, job, pdf_bytes, summary, env=os.environ, sender=send):
    """Returns 'off' | 'skipped' | 'sent' | 'failed'. Never raises."""
    if not enabled(env): return "off"
    try:
        with conn.cursor() as c:     # one attempt per job, even if two workers race
            c.execute("update storm.report_jobs set email_status='sending' where id=%s and email_status is null returning id", (job["id"],))
            if not c.fetchone(): return "skipped"
        to = job.get("requester_email")
        if not to or not to.strip().lower().endswith(ALLOWED_RECIPIENT_DOMAIN):
            status = "skipped"
        else:
            claim = (summary or {}).get("claim_number") or job.get("claim_number")
            msg = build_message(to=to, name=job.get("requester_name"), address=job.get("address") or (summary or {}).get("address"), claim_number=claim,
                                pdf_bytes=pdf_bytes, filename="Property-Storm-History-Report.pdf")
            sender(msg, env); status = "sent"
    except Exception as ex:
        status = "failed"
        # Public log: exception class + SMTP reply code + scrubbed server text only (never credentials, addresses or claim numbers).
        detail = str(getattr(ex, "smtp_error", "") or ex)
        for k in ("REPORT_EMAIL_SMTP_PASSWORD", "REPORT_EMAIL_SMTP_USER"):
            v = os.environ.get(k)
            if v: detail = detail.replace(v, "***")
        detail = re.sub(r"[\w.+-]+@[\w.-]+", "<email>", detail)
        print(f"email error: {ex.__class__.__name__} {getattr(ex, 'smtp_code', '')} {detail[:200]}", flush=True)
    try:
        with conn.cursor() as c: c.execute("update storm.report_jobs set email_status=%s, emailed_at=case when %s='sent' then now() end where id=%s", (status, status, job["id"]))
    except Exception: pass
    return status
