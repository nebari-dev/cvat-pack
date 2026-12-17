# Unit check of nebari_cvat.gateway_auth.verify() against a local key set.
# Versions are the cvat/server image's (cvat/requirements/base.txt at the
# chart's tag): the key-set caching checked at the end is PyJWT's.
# Run: uv run --no-project --python 3.12 --with "django==5.2.18" --with "pyjwt[crypto]==2.15.1" python -I tests/test_verify.py
import json, sys, threading, time, http.server
import os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chart", "files"))
sys.dont_write_bytecode = True  # no __pycache__ beside the files the chart packages
import django
from django.conf import settings
settings.configure(NEBARI_OIDC_ISSUER="https://keycloak.example.com/realms/nebari",
                   NEBARI_OIDC_JWKS_URL="http://127.0.0.1:18765/certs", NEBARI_OIDC_CLIENT_ID="cvat-cvat",
                   INSTALLED_APPS=["django.contrib.auth", "django.contrib.contenttypes"],
                   DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}})
django.setup()
import jwt
from jwt.algorithms import RSAAlgorithm
from cryptography.hazmat.primitives.asymmetric import rsa
from nebari_cvat import gateway_auth as ga

realm = rsa.generate_private_key(public_exponent=65537, key_size=2048)
other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
jwk = json.loads(RSAAlgorithm.to_jwk(realm.public_key())); jwk.update(kid="realm", alg="RS256", use="sig")
served = {"keys": [jwk], "hits": 0}
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        served["hits"] += 1
        b = json.dumps({"keys": served["keys"]}).encode(); self.send_response(200); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 18765), H); threading.Thread(target=srv.serve_forever, daemon=True).start()

now = int(time.time())
base = dict(iss=settings.NEBARI_OIDC_ISSUER, sub="u1", azp="cvat-cvat", typ="Bearer", preferred_username="cvat-boss", iat=now, exp=now + 300)
def tok(key=realm, kid="realm", alg="RS256", **over):
    return jwt.encode({**base, **over}, key, algorithm=alg, headers={"kid": kid})
cases = [
    ("valid realm-signed token for the CVAT client", tok(), True),
    ("genuine realm signature, azp=admin-cli (other client)", tok(azp="admin-cli"), False),
    ("genuine realm signature, azp=jupyterhub", tok(azp="jupyterhub"), False),
    ("expired 10 min ago", tok(iat=now - 900, exp=now - 600), False),
    ("wrong issuer", tok(iss="https://evil.example/realms/nebari"), False),
    ("ID token (typ=ID)", tok(typ="ID"), False),
    ("refresh token (typ=Refresh)", tok(typ="Refresh"), False),
    ("no typ claim", jwt.encode({k: v for k, v in base.items() if k != "typ"}, realm, algorithm="RS256", headers={"kid": "realm"}), False),
    ("no exp claim", jwt.encode({k: v for k, v in base.items() if k != "exp"}, realm, algorithm="RS256", headers={"kid": "realm"}), False),
    ("not valid yet (nbf in 10 min)", tok(nbf=now + 600), False),
    ("no preferred_username", tok(preferred_username=""), False),
    ("signed by another key, realm kid", tok(key=other), False),
    ("HS256 signed with the realm public key (alg confusion)", None, False),
    ("alg=none", jwt.encode(base, None, algorithm="none"), False),
    ("alg=none with the realm's kid", jwt.encode(base, None, algorithm="none", headers={"kid": "realm"}), False),
]
from cryptography.hazmat.primitives import serialization
pub = realm.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
import base64, hmac, hashlib
def b64(d): return base64.urlsafe_b64encode(d).rstrip(b"=").decode()
h = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "realm"}).encode()); p = b64(json.dumps(base).encode())
_i = next(i for i, c in enumerate(cases) if c[1] is None)
cases[_i] = (cases[_i][0], f"{h}.{p}.{b64(hmac.new(pub, f'{h}.{p}'.encode(), hashlib.sha256).digest())}", False)
ok = True
for name, t, expect in cases:
    try: ga.verify(t); got, why = True, "accepted"
    except Exception as e: got, why = False, f"rejected ({type(e).__name__}: {e})"
    ok &= got == expect
    print(f"{'PASS' if got == expect else 'FAIL'}  {name:58s} {why}")
# CVAT personal access tokens are never treated as JWTs
class R: META = {"HTTP_AUTHORIZATION": "Bearer AbCd1234.s3cr3tpart"}
print(("PASS" if ga._gateway_token(R) is None else "FAIL") + "  CVAT access token 'Bearer prefix.secret' left to CVAT")
ok &= ga._gateway_token(R) is None

def accepted(t):
    try: ga.verify(t); return True
    except Exception: return False
def check(name, cond):
    global ok
    ok &= bool(cond); print(f"{'PASS' if cond else 'FAIL'}  {name}")

# Tokens with unknown key ids must not turn into one key-set fetch each.
before = served["hits"]
for i in range(20): accepted(tok(key=other, kid=f"forged-{i}"))
check(f"20 tokens with unknown key ids -> at most 1 key-set fetch ({served['hits'] - before})", served["hits"] - before <= 1)

# A key taken out of the realm stops being trusted once the cached set
# expires (5 minutes), not when the pod restarts.
good = tok()
check("token accepted while its key is in the realm's set", accepted(good))
newkey = rsa.generate_private_key(public_exponent=65537, key_size=2048)
jwk2 = json.loads(RSAAlgorithm.to_jwk(newkey.public_key())); jwk2.update(kid="realm-2", alg="RS256", use="sig")
served["keys"] = [jwk2]
check("still accepted from the cached set", accepted(good))
client = ga._jwks()
client.jwk_set_cache.jwk_set_with_timestamp = None   # the cached set expires
client._last_successful_fetch = None                 # and the refetch cooldown has passed
check("token signed by the removed key is rejected after the set expires", not accepted(good))
check("token signed by the new key is accepted", accepted(tok(key=newkey, kid="realm-2")))

# Keycloak unreachable: an error of its own, which the middleware answers with 503.
srv.shutdown(); srv.server_close()
client.jwk_set_cache.jwk_set_with_timestamp = None
try: ga.verify(tok(key=newkey, kid="realm-2")); got = "accepted"
except jwt.PyJWKClientConnectionError: got = "connection error"
except Exception as e: got = type(e).__name__
check(f"key set unreachable and nothing cached -> PyJWKClientConnectionError ({got})", got == "connection error")
sys.exit(0 if ok else 1)
