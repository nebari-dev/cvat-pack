# The API password page and the middleware together, with verify() stubbed
# and Django's CSRF checks on. CVAT itself is not needed: cvat.urls is
# replaced by a URL conf with one view that names the request's user. Versions are the cvat/server image's
# (cvat/requirements/base.txt at the chart's tag).
# Run: uv run --no-project --python 3.12 --with "django==5.2.18" --with "pyjwt[crypto]==2.15.1" --with "djangorestframework==3.18.3" python -I tests/test_api_password.py
import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chart", "files"))
sys.dont_write_bytecode = True  # no __pycache__ beside the files the chart packages
_cvat = types.ModuleType("cvat"); _cvat.__path__ = []
from django.http import HttpResponse
from django.urls import path
_cvat_urls = types.ModuleType("cvat.urls")
_cvat_urls.urlpatterns = [path("whoami", lambda r: HttpResponse(r.user.get_username() or "anon"))]
sys.modules.update({"cvat": _cvat, "cvat.urls": _cvat_urls})

import django
from django.conf import settings
settings.configure(
    DEBUG=False, SECRET_KEY="t", ALLOWED_HOSTS=["*"], ROOT_URLCONF="nebari_cvat.urls",
    INSTALLED_APPS=["django.contrib.auth","django.contrib.contenttypes","django.contrib.sessions","rest_framework.authtoken"],
    DATABASES={"default":{"ENGINE":"django.db.backends.sqlite3","NAME":":memory:"}},
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware","django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware","nebari_cvat.gateway_auth.GatewayTokenMiddleware"],
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend","nebari_cvat.gateway_auth.GatewayTokenBackend"],
    AUTH_PASSWORD_VALIDATORS=[{"NAME":"django.contrib.auth.password_validation.MinimumLengthValidator","OPTIONS":{"min_length":8}},
        {"NAME":"django.contrib.auth.password_validation.CommonPasswordValidator"}],
    NEBARI_OIDC_ISSUER="i", NEBARI_OIDC_JWKS_URL="u", NEBARI_OIDC_CLIENT_ID="c", NEBARI_CVAT_ORG_SLUG="",
    NEBARI_CVAT_ADMIN_GROUPS=["/cvat-admins"], NEBARI_CVAT_ALLOWED_GROUPS=[],
    IAM_ADMIN_ROLE="admin", IAM_DEFAULT_ROLE="user",
    NEBARI_CVAT_API_PASSWORD=True,  # global.login.apiPassword.enabled
)
django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from django.contrib.auth.models import Group, User
from rest_framework.authtoken.models import Token
Group.objects.create(name="admin"); Group.objects.create(name="user")
import jwt, re
from nebari_cvat import gateway_auth
TOK = "aaa.bbb.ccc"
def fake_verify(t):
    if t != TOK: raise jwt.InvalidTokenError("bad")
    return {"preferred_username":"alice","sid":"s1","groups":[],"email":"a@x"}
gateway_auth.verify = fake_verify
from django.test import Client
ok = 0
def check(name, cond):
    global ok
    print(("PASS" if cond else "FAIL"), name); ok += bool(cond)
    if not cond: sys.exit(1)
URL = "/api/nebari/api-password"
gw = {"HTTP_AUTHORIZATION": f"Bearer {TOK}"}
def csrf_of(r): return re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', r.content).group(1).decode()
def shown(r):
    m = re.search(rb'<code id="api-password">([^<]+)</code>', r.content)
    return m.group(1).decode() if m else None
alice = lambda: User.objects.get(username="alice")

c = Client(enforce_csrf_checks=True)
check("no gateway token, no session -> 403", c.get(URL).status_code == 403)
r = c.get(URL, **gw); check("GET via gateway -> 200 form", r.status_code == 200 and b"csrfmiddlewaretoken" in r.content)
check("account starts with no usable password", not alice().has_usable_password())
check("no remove button without a password", b'value="remove"' not in r.content)
check("session alone (no gateway token) -> 403", c.get(URL).status_code == 403)
# That request ended the gateway's session (test_middleware.py), so the next
# gateway request signs in again and Django rotates the CSRF token.
csrf = csrf_of(c.get(URL, **gw))
check("POST without CSRF token -> 403", c.post(URL, {"action":"generate"}, **gw).status_code == 403)
check("POST remove without CSRF token -> 403", c.post(URL, {"action":"remove"}, **gw).status_code == 403)
check("still no password after the refused posts", not alice().has_usable_password())
check("POST without an action -> 400", c.post(URL, {"csrfmiddlewaretoken":csrf}, **gw).status_code == 400)
check("POST unknown action -> 400", c.post(URL, {"csrfmiddlewaretoken":csrf,"action":"set"}, **gw).status_code == 400)
# The old form's fields: a password the client picks is never used.
r = c.post(URL, {"csrfmiddlewaretoken":csrf,"new_password1":"password","new_password2":"password"}, **gw)
check("client-chosen password (old form) -> 400, nothing set", r.status_code == 400 and not alice().has_usable_password())
r = c.post(URL, {"csrfmiddlewaretoken":csrf,"action":"generate","new_password1":"password","new_password2":"password","password":"password"}, **gw)
pw1 = shown(r)
check("POST generate -> 200, password shown once", r.status_code == 200 and pw1 is not None)
check("generated password is 256 random bits (64 hex)", re.fullmatch(r"[0-9a-f]{64}", pw1) is not None)
check("a password the client sent alongside is ignored", not alice().check_password("password") and alice().check_password(pw1))
check("response is not cacheable", "no-store" in r.headers.get("Cache-Control", ""))
r = c.get(URL, **gw)
check("the form never shows the password again", pw1.encode() not in r.content and b'value="remove"' in r.content)
check("password login works (what FiftyOne does)", Client().login(username="alice", password=pw1))
c2 = Client(enforce_csrf_checks=True); c2.login(username="alice", password=pw1)
check("the password session is signed in", c2.get("/whoami").content == b"alice")
check("password session cannot change it (no gateway token) -> 403", c2.get(URL).status_code == 403)
check("password session cannot post to it either -> 403", c2.post(URL, {"action":"generate"}).status_code == 403)
check("forged token -> 401", Client().get(URL, HTTP_AUTHORIZATION="Bearer x.y.z").status_code == 401)
check("PUT refused (CSRF 403 or 405)", c.put(URL, **gw).status_code in (403, 405))

# A new password replaces the old one and everything the old one handed out.
Token.objects.create(user=alice())  # what POST /api/auth/login gives a password login
csrf = csrf_of(c.get(URL, **gw))
pw2 = shown(c.post(URL, {"csrfmiddlewaretoken":csrf,"action":"generate"}, **gw))
check("generating again gives a different password", pw2 and pw2 != pw1)
check("the old password no longer works", not alice().check_password(pw1) and alice().check_password(pw2))
check("the old password's REST token is revoked", not Token.objects.filter(user=alice()).exists())
check("the old password's session is ended", c2.get("/whoami").content == b"anon")
check("this browser's gateway session is kept", c.get(URL, **gw).status_code == 200)

Token.objects.create(user=alice())
csrf = csrf_of(c.get(URL, **gw))
r = c.post(URL, {"csrfmiddlewaretoken":csrf,"action":"remove"}, **gw)
check("POST remove -> 200", r.status_code == 200 and b"removed" in r.content)
check("no usable password after remove", not alice().has_usable_password() and not alice().check_password(pw2))
check("password login refused after remove", not Client().login(username="alice", password=pw2))
check("REST token revoked on remove", not Token.objects.filter(user=alice()).exists())

# Switched off (the chart's default): the path is not routed at all.
import importlib
from django.urls import clear_url_caches
import nebari_cvat.urls
settings.NEBARI_CVAT_API_PASSWORD = False
importlib.reload(nebari_cvat.urls); clear_url_caches()
check("switched off: the page is not served (404), through the gateway too", c.get(URL, **gw).status_code == 404)
check("switched off: a post is not served either", c.post(URL, {"action":"generate"}, **gw).status_code in (403, 404) and not alice().has_usable_password())
check("switched off: CVAT's own URLs still are", c.get("/whoami", **gw).content == b"alice")
print(f"{ok} passed")
