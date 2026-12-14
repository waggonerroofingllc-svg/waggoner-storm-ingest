import socket, ssl, smtplib
for host, port in (("smtp.gmail.com",465),("smtp.gmail.com",587),("smtp.gmail.com",25),("www.google.com",443)):
    try:
        s = socket.create_connection((host, port), timeout=10)
        if port == 465:
            s = ssl.create_default_context().wrap_socket(s, server_hostname=host)
        s.settimeout(10)
        print(host, port, "connected; banner:", s.recv(120)[:80] if port != 443 else b"(tls ok)")
        s.close()
    except Exception as e:
        print(host, port, "FAIL", type(e).__name__, str(e)[:120])
