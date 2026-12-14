# Login-only diagnostic. Never sends a message. Prints only reply codes and scrubbed server text.
import os, smtplib, ssl
user = os.environ.get("REPORT_EMAIL_SMTP_USER", ""); pw = os.environ.get("REPORT_EMAIL_SMTP_PASSWORD", "")
print("user set:", bool(user), "user is tyler@:", user.strip().lower() == "tyler@waggonerroofing.com", "pw length:", len(pw), "pw has space:", " " in pw)
def scrub(s):
    s = str(s)
    for v in (pw, pw.replace(" ", ""), user):
        if v: s = s.replace(v, "***")
    return s[:300]
for label, strip in (("as stored", False), ("spaces removed", True)):
    p = pw.replace(" ", "") if strip else pw
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as s:
            code, resp = s.login(user, p); print(label, "465 login ok", code)
    except Exception as e:
        print(label, "465", type(e).__name__, getattr(e, "smtp_code", ""), scrub(getattr(e, "smtp_error", e)))
try:
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
        s.ehlo(); s.starttls(context=ssl.create_default_context()); s.ehlo()
        code, resp = s.login(user, pw); print("587 login ok", code)
except Exception as e:
    print("587", type(e).__name__, getattr(e, "smtp_code", ""), scrub(getattr(e, "smtp_error", e)))
