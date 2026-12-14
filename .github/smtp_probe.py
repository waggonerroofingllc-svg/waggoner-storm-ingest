# Step-by-step SMTP diagnostic. Never sends a message. Never prints credentials.
import os, smtplib, ssl, socket
user = os.environ.get("REPORT_EMAIL_SMTP_USER", ""); pw = os.environ.get("REPORT_EMAIL_SMTP_PASSWORD", "")
def scrub(s):
    s = str(s)
    for v in (pw, user):
        if v: s = s.replace(v, "***")
    return s[:200]
print("runner egress ip check:")
try:
    import urllib.request; print(" ", urllib.request.urlopen("https://api.ipify.org", timeout=10).read().decode())
except Exception as e: print("  ip check failed", type(e).__name__)
for port in (465, 587):
    print("== port", port)
    try:
        if port == 465:
            s = smtplib.SMTP_SSL("smtp.gmail.com", port, context=ssl.create_default_context(), timeout=30)
        else:
            s = smtplib.SMTP("smtp.gmail.com", port, timeout=30)
        print("  connect/greeting:", s.noop()[0] if False else "ok")
        code, resp = s.ehlo(); print("  EHLO", code, scrub(resp)[:80])
        if port == 587:
            code, resp = s.starttls(context=ssl.create_default_context()); print("  STARTTLS", code)
            code, resp = s.ehlo(); print("  EHLO2", code)
        try:
            code, resp = s.login(user, pw); print("  LOGIN", code)
        except Exception as e:
            print("  LOGIN", type(e).__name__, getattr(e, "smtp_code", ""), scrub(getattr(e, "smtp_error", e)))
        try: s.quit()
        except Exception: pass
    except Exception as e:
        print("  setup", type(e).__name__, scrub(e))
