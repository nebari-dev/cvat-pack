# nebari_cvat.settings over a stand-in for cvat.settings.production: the
# middleware lands right after Django's AuthenticationMiddleware, the env is
# parsed, and this module's INFO lines reach the pod log. No Django needed.
# Run: uv run --no-project --python 3.12 python -I tests/test_settings.py
import io, logging, logging.config, os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chart", "files"))
sys.dont_write_bytecode = True  # no __pycache__ beside the files the chart packages
prod = types.ModuleType("cvat.settings.production")
prod.MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "cvat.apps.iam.middleware.ContextMiddleware",
]
prod.AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
# CVAT's shape: a console handler on the root logger, whose level stays at
# the default (WARNING).
prod.LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"standard": {"format": "%(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "standard", "stream": "ext://sys.stderr"}},
    "root": {"handlers": ["console"]},
    "loggers": {"django": {"level": "INFO"}},
}
prod.ROOT_URLCONF = "cvat.urls"
cvat = types.ModuleType("cvat"); cvat.__path__ = []
cvat_settings = types.ModuleType("cvat.settings"); cvat_settings.__path__ = []
sys.modules.update({"cvat": cvat, "cvat.settings": cvat_settings, "cvat.settings.production": prod})
os.environ.update(
    NEBARI_OIDC_ISSUER="https://kc/realms/nebari", NEBARI_OIDC_JWKS_URL="http://kc/certs", NEBARI_OIDC_CLIENT_ID="team-a-cvat",
    NEBARI_CVAT_ADMIN_GROUPS=" /team-a-cvat-admins , ", NEBARI_CVAT_ALLOWED_GROUPS="/team-a",
)
ok = True
def check(name, cond):
    global ok
    ok &= bool(cond); print(f"{'PASS' if cond else 'FAIL'}  {name}")

from nebari_cvat import settings as s
i = s.MIDDLEWARE.index("nebari_cvat.gateway_auth.GatewayTokenMiddleware")
check("middleware sits right after AuthenticationMiddleware", s.MIDDLEWARE[i - 1] == "django.contrib.auth.middleware.AuthenticationMiddleware")
check("and before CVAT's IAM context", i < s.MIDDLEWARE.index("cvat.apps.iam.middleware.ContextMiddleware"))
check("CVAT's own middleware list is not changed in place", "nebari_cvat.gateway_auth.GatewayTokenMiddleware" not in prod.MIDDLEWARE)
check("the gateway backend is added after CVAT's", s.AUTHENTICATION_BACKENDS == ["django.contrib.auth.backends.ModelBackend", "nebari_cvat.gateway_auth.GatewayTokenBackend"])
check("URL conf is this module's", s.ROOT_URLCONF == "nebari_cvat.urls")
check("admin groups parsed, blanks dropped", s.NEBARI_CVAT_ADMIN_GROUPS == ["/team-a-cvat-admins"])
check("allowed groups parsed", s.NEBARI_CVAT_ALLOWED_GROUPS == ["/team-a"])
check("CVAT's loggers are kept", s.LOGGING["loggers"]["django"] == {"level": "INFO"} and "nebari_cvat" not in prod.LOGGING["loggers"])

buf = io.StringIO(); sys.stderr, real = buf, sys.stderr
try:
    logging.config.dictConfig(s.LOGGING)
    logging.getLogger("nebari_cvat").info("gateway login: alice (created=True, admin=False)")
    logging.getLogger("some.other.module").info("dropped")
finally:
    sys.stderr = real
check("this module's INFO lines reach the console handler", "gateway login: alice" in buf.getvalue())
check("other modules' INFO lines stay as CVAT has them", "dropped" not in buf.getvalue())

check("API password page off when NEBARI_CVAT_API_PASSWORD is unset", s.NEBARI_CVAT_API_PASSWORD is False)
import importlib
for value, want in (("true", True), ("True", True), ("false", False), ("", False), ("1", False)):
    os.environ["NEBARI_CVAT_API_PASSWORD"] = value; del sys.modules["nebari_cvat.settings"]
    check(f"NEBARI_CVAT_API_PASSWORD={value!r} -> {want}", importlib.import_module("nebari_cvat.settings").NEBARI_CVAT_API_PASSWORD is want)
del os.environ["NEBARI_CVAT_API_PASSWORD"]

del os.environ["NEBARI_CVAT_ALLOWED_GROUPS"]; del sys.modules["nebari_cvat.settings"]
s2 = importlib.import_module("nebari_cvat.settings")
check("no allowed groups set -> no gate (acknowledgeAllUsers)", s2.NEBARI_CVAT_ALLOWED_GROUPS == [])
del os.environ["NEBARI_OIDC_CLIENT_ID"]; del sys.modules["nebari_cvat.settings"]
try: importlib.import_module("nebari_cvat.settings"); started = True
except KeyError: started = False
check("missing NEBARI_OIDC_CLIENT_ID -> CVAT does not start", not started)
sys.exit(0 if ok else 1)
