# The gateway-login middleware with verify() stubbed: who gets a session,
# what ends one, the group gate, the admin sync and the register block. CVAT
# itself is not needed: cvat.urls is replaced by a URL conf with one view that
# names the request's user. Versions are the cvat/server image's.
# Run: uv run --no-project --python 3.12 --with "django==5.2.18" --with "pyjwt[crypto]==2.15.1" --with "djangorestframework==3.18.3" python -I tests/test_middleware.py
import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chart", "files"))
sys.dont_write_bytecode = True  # no __pycache__ beside the files the chart packages
from django.http import HttpResponse
from django.urls import path
_cvat = types.ModuleType("cvat"); _cvat.__path__ = []
_cvat_urls = types.ModuleType("cvat.urls")
_cvat_urls.urlpatterns = [
    path("whoami", lambda r: HttpResponse(r.user.get_username() or "anon")),
    # Stands in for CVAT's own view: reaching it would mean the block failed.
    path("api/auth/register", lambda r: HttpResponse("registered", status=201)),
]
sys.modules.update({"cvat": _cvat, "cvat.urls": _cvat_urls})

import django
from django.conf import settings
settings.configure(
    DEBUG=False, SECRET_KEY="t", ALLOWED_HOSTS=["*"], ROOT_URLCONF="nebari_cvat.urls",
    INSTALLED_APPS=["django.contrib.auth","django.contrib.contenttypes","django.contrib.sessions","rest_framework.authtoken"],
    DATABASES={"default":{"ENGINE":"django.db.backends.sqlite3","NAME":":memory:"}},
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware","nebari_cvat.gateway_auth.GatewayTokenMiddleware"],
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend","nebari_cvat.gateway_auth.GatewayTokenBackend"],
    NEBARI_OIDC_ISSUER="i", NEBARI_OIDC_JWKS_URL="u", NEBARI_OIDC_CLIENT_ID="c", NEBARI_CVAT_ORG_SLUG="",
    NEBARI_CVAT_ADMIN_GROUPS=["/cvat-admins"], NEBARI_CVAT_ALLOWED_GROUPS=[],
    IAM_ADMIN_ROLE="admin", IAM_DEFAULT_ROLE="user",
)
django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from django.contrib.auth.models import Group, User
from django.contrib.sessions.models import Session
from django.test import Client, override_settings
Group.objects.create(name="admin"); Group.objects.create(name="user")
import jwt
from nebari_cvat import gateway_auth

# Tokens are "<user>.<sid>.<groups joined by +>"; verify() is stubbed to read
# the claims back out, so each case states exactly what the token says.
synced = []
def fake_verify(t):
    user, sid, groups = t.split(".")
    if user == "forged": raise jwt.InvalidTokenError("bad signature")
    if user == "nokeys": raise jwt.PyJWKClientConnectionError("connection refused")
    return {"preferred_username": user, "sid": sid, "groups": [g for g in groups.split("+") if g], "email": f"{user}@x"}
gateway_auth.verify = fake_verify
_sync = gateway_auth.GatewayTokenBackend.sync_user
def counting_sync(self, claims):
    synced.append(claims["preferred_username"]); return _sync(self, claims)
gateway_auth.GatewayTokenBackend.sync_user = counting_sync
def gw(user, sid="s1", groups=""): return {"HTTP_AUTHORIZATION": f"Bearer {user}.{sid}.{groups}"}
def who(c, **kw): return c.get("/whoami", **kw).content.decode()
def u(name): return User.objects.get(username=name)
def is_admin(name): return u(name).is_superuser and u(name).is_staff and u(name).groups.filter(name="admin").exists()

ok = 0
def check(name, cond):
    global ok
    print(("PASS" if cond else "FAIL"), name); ok += bool(cond)
    if not cond: sys.exit(1)

# --- sign-in and the session it starts
c = Client()
check("no token, no session -> anonymous", who(c) == "anon")
check("gateway token signs the user in", who(c, **gw("alice")) == "alice")
check("the account is created without a usable password", not u("alice").has_usable_password())
check("a new account gets CVAT's default role, not admin", u("alice").groups.filter(name="user").exists() and not is_admin("alice"))
n = len(synced); who(c, **gw("alice")); who(c, **gw("alice"))
check("same Keycloak session: no further account sync", len(synced) == n)
who(c, **gw("alice", sid="s2"))
check("a new Keycloak session syncs again", len(synced) == n + 1)
check("forged token -> 401, whatever session the browser holds", c.get("/whoami", **gw("forged")).status_code == 401)
check("key set unreachable -> 503, not 401", c.get("/whoami", **gw("nokeys")).status_code == 503)

# --- a gateway-started session is worth nothing without a gateway token
key = c.session.session_key
check("the session exists", Session.objects.filter(session_key=key).exists())
check("its cookie alone (no gateway token) -> anonymous", who(c) == "anon")
check("and the session is ended on the server", not Session.objects.filter(session_key=key).exists())
check("the gateway signs the user in again", who(c, **gw("alice", sid="s2")) == "alice")
stolen = Client(); stolen.cookies["sessionid"] = c.session.session_key
check("a copied session cookie, replayed in-cluster -> anonymous", who(stolen) == "anon")
a = u("alice"); a.set_password("Zq8!vLm2#pRt-long"); a.save()
api = Client(); api.login(username="alice", password="Zq8!vLm2#pRt-long")
check("a password session (API client) still works without a token", who(api) == "alice" and who(api) == "alice")

# --- another user on the same browser
check("a different user's token switches the session", who(c, **gw("bob")) == "bob" and who(c, **gw("bob")) == "bob")

# --- admin follows the token, both ways, without waiting for a new Keycloak session
d = Client()
check("admin group in the token -> CVAT admin", who(d, **gw("carol", groups="/cvat-admins")) == "carol" and is_admin("carol"))
who(d, **gw("carol", groups="/other"))
check("group gone at the next token (same Keycloak session) -> demoted", not is_admin("carol") and not u("carol").is_superuser and not u("carol").is_staff)
check("demoted account keeps the default role", u("carol").groups.filter(name="user").exists())
who(d, **gw("carol", groups="/cvat-admins+/other"))
check("group back -> admin again", is_admin("carol"))
n = len(synced); who(d, **gw("carol", groups="/cvat-admins+/other"))
check("unchanged admin result: no further sync", len(synced) == n)
e = Client(); who(e, **gw("dave", groups="/cvat-admins-not"))
check("a group that only resembles the admin group grants nothing", not is_admin("dave"))

# --- the instance's own group gate (an instance with groups set)
with override_settings(NEBARI_CVAT_ALLOWED_GROUPS=["/team-a"]):
    f = Client()
    r = f.get("/whoami", **gw("mallory", groups="/team-b"))
    check("gate set, token without the group -> 403", r.status_code == 403)
    check("no account is created for the refused user", not User.objects.filter(username="mallory").exists())
    check("no groups claim at all -> 403", f.get("/whoami", **gw("mallory2")).status_code == 403 and not User.objects.filter(username="mallory2").exists())
    check("a member gets in", who(f, **gw("erin", groups="/team-a")) == "erin")
    key = f.session.session_key
    r = f.get("/whoami", **gw("erin", groups="/team-b"))
    check("member removed from the group mid-session -> 403", r.status_code == 403)
    check("and their session is ended", not Session.objects.filter(session_key=key).exists())
    check("an existing account outside the group is refused too", Client().get("/whoami", **gw("alice")).status_code == 403)
    check("admin group alone does not pass the gate", f.get("/whoami", **gw("frank", groups="/cvat-admins")).status_code == 403)
check("no gate set: any realm user gets in (acknowledgeAllUsers)", who(Client(), **gw("grace")) == "grace")

# --- an account deactivated in CVAT stays out
h = Client(); who(h, **gw("heidi"))
x = u("heidi"); x.is_active = False; x.save()
check("inactive account -> 403", h.get("/whoami", **gw("heidi")).status_code == 403)
check("inactive account on a new browser -> 403", Client().get("/whoami", **gw("heidi", sid="s9")).status_code == 403)

# --- accounts come from Keycloak only
check("POST /api/auth/register -> 403", Client().post("/api/auth/register", {"username": "x"}).status_code == 403)
check("with a trailing slash -> 403", Client().post("/api/auth/register/", {"username": "x"}).status_code == 403)
check("signed in through the gateway -> 403", c.post("/api/auth/register", {"username": "x"}, **gw("bob")).status_code == 403)
check("GET -> 403", Client().get("/api/auth/register").status_code == 403)

# --- the API password page is off unless switched on (test_api_password.py)
check("API password page not served by default -> 404", c.get("/api/nebari/api-password", **gw("bob")).status_code == 404)

# --- what is not a gateway token is left to CVAT
check("a CVAT access token (Bearer prefix.secret) is not treated as a gateway token", who(Client(), HTTP_AUTHORIZATION="Bearer AbCd1234.s3cr3tpart") == "anon")
check("basic auth is passed through untouched", who(Client(), HTTP_AUTHORIZATION="Basic YWxpY2U6eA==") == "anon")
print(f"{ok} passed")
