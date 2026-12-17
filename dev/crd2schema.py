# CustomResourceDefinition (YAML) -> the JSON schemas kubeconform reads, one
# per version: <outdir>/<group>/<kind>_<version>.json.
#
# Every object schema that lists properties gets additionalProperties: false
# (unless it preserves unknown fields), so kubeconform rejects a field the CRD
# does not define, as the API server would prune or refuse it.
#
# Run: uv run --no-project --with pyyaml python -I dev/crd2schema.py <crd.yaml> <outdir> [Kind ...]
# With kinds given, only those CRDs in the file are converted.
import json, os, sys

import yaml


def strict(node):
    if isinstance(node, dict):
        if (
            "properties" in node
            and "additionalProperties" not in node
            and not node.get("x-kubernetes-preserve-unknown-fields")
        ):
            node["additionalProperties"] = False
        if node.get("x-kubernetes-int-or-string") and "type" not in node and "anyOf" not in node:
            node["oneOf"] = [{"type": "string"}, {"type": "integer"}]
        for value in node.values():
            strict(value)
    elif isinstance(node, list):
        for value in node:
            strict(value)
    return node


crd_path, outdir, kinds = sys.argv[1], sys.argv[2], set(sys.argv[3:])
for crd in yaml.safe_load_all(open(crd_path)):
    if not crd or crd.get("kind") != "CustomResourceDefinition":
        continue
    if kinds and crd["spec"]["names"]["kind"] not in kinds:
        continue
    group = crd["spec"]["group"]
    kind = crd["spec"]["names"]["kind"].lower()
    for version in crd["spec"]["versions"]:
        schema = strict(version["schema"]["openAPIV3Schema"])
        path = os.path.join(outdir, group, f"{kind}_{version['name']}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(schema, f, indent=2, sort_keys=True)
            f.write("\n")
        print(path)
