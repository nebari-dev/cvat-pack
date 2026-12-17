# The backend pods roll on a login-module change only if the hash in
# chart/values.yaml (cvat.cvat.backend.annotations) is the module's. This
# fails when it is stale, and prints the value to put there.
# Run: uv run --no-project --python 3.12 python -I tests/test_module_hash.py
import glob, hashlib, os, re, sys
here = os.path.dirname(os.path.abspath(__file__))
files = sorted(glob.glob(os.path.join(here, "..", "chart", "files", "nebari_cvat", "*.py")))
want = hashlib.sha256(b"".join(open(f, "rb").read() for f in files)).hexdigest()[:16]
values = open(os.path.join(here, "..", "chart", "values.yaml")).read()
m = re.search(r'^\s*nebari\.dev/gateway-auth-sha256:\s*"([0-9a-f]+)"\s*$', values, re.M)
have = m.group(1) if m else None
if have == want:
    print(f"PASS  chart/values.yaml carries the login module's hash ({want}, {len(files)} files)")
    sys.exit(0)
print(f'FAIL  chart/values.yaml has {have!r}; set nebari.dev/gateway-auth-sha256: "{want}"')
sys.exit(1)
