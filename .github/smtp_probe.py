# SMTP AUTH diagnostic. Never sends a message. Never prints credentials.
import os, smtplib, ssl, base64
user = os.environ.get("REPORT_EMAIL_SMTP_USER", ""); pw = os.environ.get("REPORT_EMAIL_SMTP_PASSWORD", "")
def scrub(s):
    s = str(s)
    for v in (pw, user, base64.b64encode(pw.encode()).decode(), base64.b64encode(user.encode()).decode()):
        if v: s = s.replace(v, "***")
    return s[:300]
s = smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30)
code, resp = s.ehlo()
print("EHLO auth line:", [l for l in resp.decode(errors="replace").splitlines() if l.upper().startswith("AUTH")])
print("esmtp features:", sorted(s.esmtp_features.keys()))
print("has_extn auth:", s.has_extn("auth"))
try:
    code, resp = s.docmd("AUTH", "LOGIN")
    print("AUTH LOGIN ->", code, scrub(resp))
    code, resp = s.docmd(base64.b64encode(user.encode()).decode())
    print("username step ->", code, scrub(resp))
except Exception as e:
    print("AUTH LOGIN", type(e).__name__, scrub(e))
