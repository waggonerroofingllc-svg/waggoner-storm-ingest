# SMTP AUTH diagnostic. Never sends a message. Never prints credentials.
import os, smtplib, ssl, base64
user = os.environ.get("REPORT_EMAIL_SMTP_USER", ""); pw = os.environ.get("REPORT_EMAIL_SMTP_PASSWORD", "")
def scrub(s):
    s = str(s)
    for v in (pw, user, base64.b64encode(pw.encode()).decode()):
        if v: s = s.replace(v, "***")
    return s[:300]
print("pw chars:", len(pw), "letters:", sum(c.isalpha() for c in pw), "digits:", sum(c.isdigit() for c in pw), "other:", sum(not c.isalnum() for c in pw))
s = smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30)
s.ehlo()
s.docmd("AUTH", "LOGIN")
s.docmd(base64.b64encode(user.encode()).decode())
try:
    code, resp = s.docmd(base64.b64encode(pw.encode()).decode())
    print("password step ->", code, scrub(resp))
except Exception as e:
    print("password step", type(e).__name__, scrub(e))
