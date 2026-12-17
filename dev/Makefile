# dev/Makefile: local and CI checks for cvat-pack. Run from the repo root as
# `make -C dev <target>`.
#
#   make lint          helm lint, with the example values and the minimal ones
#   make template      render both, check the renders (yq), and check that the
#                      render guards fail with their messages
#   make kubeconform   schema-check both renders, strict, against Kubernetes
#                      $(KUBE_VERSION) and the CRD schemas in dev/schemas
#   make test          the login module's tests, as their run lines say
#   make all           all of the above
#
#   make vendor CVAT_VERSION=v2.85.0
#                      re-vendor the upstream CVAT chart and re-apply
#                      patches/ (scripts/vendor-cvat.sh)
#   make schemas       regenerate dev/schemas from the pinned CRD versions
#
# Needs: helm (CI pins the version Argo CD bundles; see
# .github/workflows/lint.yaml), yq v4 (mikefarah), kubeconform, uv, curl.
# Each target works in its own directory under a temporary one, removes it
# when it passes and leaves it for inspection when it fails.

HELM ?= helm
YQ ?= yq
KUBECONFORM ?= kubeconform
UV ?= uv
ROOT := $(abspath ..)
CHART := $(ROOT)/chart
EXAMPLE := $(ROOT)/examples/nebari-values.yaml
OUT := $(shell mktemp -d "$${TMPDIR:-/tmp}/cvat-pack.XXXXXX")
RELEASE := cvat
NAMESPACE := cvat

# The least a render needs.
MINIMAL := --set hostname=cvat.example.com \
	--set global.login.keycloak.url=https://keycloak.example.com \
	--set 'global.login.groups={/team-a}'

# Kubernetes schemas: yannh/kubernetes-json-schema pinned to a commit, so a
# change there cannot turn CI red on its own. Keep KUBE_VERSION at the oldest
# version the pack supports.
KUBE_VERSION := 1.34.0
K8S_SCHEMAS := https://raw.githubusercontent.com/yannh/kubernetes-json-schema/e62c03bd5a52fd34ff6ac28d083e2a300e0ae7c1/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json
CRD_SCHEMAS := $(ROOT)/dev/schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json

# The CRD versions dev/schemas is generated from (make schemas): the
# nebari-operator release, and the Envoy Gateway release Nebari installs,
# with the Gateway API CRDs it bundles.
NEBARI_OPERATOR_VERSION := v0.2.0
ENVOY_GATEWAY_VERSION := v1.9.4

CVAT_VERSION ?=

# This target's own directory, and its removal (with the temporary directory
# once it is empty).
DIR = $(OUT)/$@
CLEAN = rm -rf $(DIR); rmdir $(OUT) 2>/dev/null || true

# $(call render,<dir>): the example and the minimal values, rendered.
define render
@mkdir -p $(1)
@$(HELM) template $(RELEASE) $(CHART) -n $(NAMESPACE) -f $(EXAMPLE) > $(1)/example.yaml
@$(HELM) template $(RELEASE) $(CHART) -n $(NAMESPACE) $(MINIMAL) > $(1)/minimal.yaml
endef

.PHONY: all lint template guard kubeconform test vendor schemas

all: lint template kubeconform test

lint:
	$(HELM) lint $(CHART) -f $(EXAMPLE)
	$(HELM) lint $(CHART) $(MINIMAL)
	@$(CLEAN)

template:
	$(call render,$(DIR))
	@echo "Rendered: example $$(grep -c '^kind:' $(DIR)/example.yaml) objects, minimal $$(grep -c '^kind:' $(DIR)/minimal.yaml)"
	@# Every image pinned by digest, in both renders.
	@for f in example minimal; do \
	  bad=$$($(YQ) '.. | select(has("image")) | .image | select(test("@sha256:") | not)' $(DIR)/$$f.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL $$f: images not pinned by digest: $$bad"; exit 1; }; \
	done
	@# Nothing from the CVAT chart's disabled parts.
	@! grep -E '^kind: (Ingress|IngressRoute|Middleware)$$|nuclio|traefik' $(DIR)/example.yaml || { echo "FAIL: ingress, nuclio or traefik rendered"; exit 1; }
	@# Every pod template on amd64 and the example's node pool.
	@bad=$$($(YQ) 'select(.spec.template.spec) | select(.spec.template.spec.nodeSelector["kubernetes.io/arch"] != "amd64" or .spec.template.spec.nodeSelector["node-pool"] != "team-a") | .kind + "/" + .metadata.name' $(DIR)/example.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL: pod templates without the node selector: $$bad"; exit 1; }
	@# Every backend workload: the login module loaded, its account, the share read-only.
	@bad=$$($(YQ) 'select(.spec.template.metadata.labels.tier == "backend") | select( \
	    ([.spec.template.spec.containers[0].env[] | select(.name == "DJANGO_SETTINGS_MODULE" and .value == "nebari_cvat.settings")] | length) != 1 \
	    or .spec.template.spec.serviceAccountName != "cvat" \
	    or ([.spec.template.spec.containers[0].volumeMounts[] | select(.mountPath == "/opt/nebari/nebari_cvat")] | length) != 1 \
	    or ([.spec.template.spec.volumes[] | select(.persistentVolumeClaim.claimName == "team-a-share" and .persistentVolumeClaim.readOnly == true)] | length) != 1 \
	  ) | .kind + "/" + .metadata.name' $(DIR)/example.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL: backend workloads without the login module, account or share: $$bad"; exit 1; }
	@# The gateway admits only the example's group, and CVAT checks the same list.
	@[ "$$($(YQ) 'select(.kind == "SecurityPolicy") | .spec.authorization.rules[0].principal.jwt.claims[0].values | join(",")' $(DIR)/example.yaml)" = "/team-a" ] || { echo "FAIL: SecurityPolicy groups"; exit 1; }
	@[ "$$($(YQ) 'select(.metadata.name == "cvat-backend-server") | .spec.template.spec.containers[0].env[] | select(.name == "NEBARI_CVAT_ALLOWED_GROUPS") | .value' $(DIR)/example.yaml)" = "/team-a" ] || { echo "FAIL: NEBARI_CVAT_ALLOWED_GROUPS"; exit 1; }
	@# Hardening (patches/pod-hardening.patch): every pod on an account of its
	@# own, never the namespace's default; frontend, OPA, Kvrocks and Postgres on
	@# cvat-services with no token; every CVAT container but the permission fix
	@# with no privilege escalation, no capabilities and RuntimeDefault seccomp;
	@# the permission fix with its own small resources.
	@for f in example minimal; do \
	  bad=$$($(YQ) 'select(.spec.template.spec) | select((.spec.template.spec.serviceAccountName // "default") == "default") | .kind + "/" + .metadata.name' $(DIR)/$$f.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL $$f: pods on the default account: $$bad"; exit 1; }; \
	  bad=$$($(YQ) 'select(.spec.template.spec) | select(.metadata.name == "cvat-frontend" or .metadata.name == "cvat-opa" or .metadata.name == "cvat-kvrocks" or .metadata.name == "cvat-postgres") | select(.spec.template.spec.serviceAccountName != "cvat-services" or .spec.template.spec.automountServiceAccountToken != false) | .kind + "/" + .metadata.name' $(DIR)/$$f.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL $$f: not on cvat-services without a token: $$bad"; exit 1; }; \
	  bad=$$($(YQ) 'select(.spec.template.metadata.labels.app == "cvat-app") | .spec.template.spec.containers[] | select(.securityContext.allowPrivilegeEscalation != false or (.securityContext.capabilities.drop // [] | contains(["ALL"]) | not) or .securityContext.seccompProfile.type != "RuntimeDefault" or .securityContext.runAsNonRoot != true) | .name' $(DIR)/$$f.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL $$f: CVAT containers without the hardened security context: $$bad"; exit 1; }; \
	  bad=$$($(YQ) 'select(.spec.template.spec.initContainers) | .spec.template.spec.initContainers[] | select(.name == "user-data-permission-fix") | select(.resources.requests.cpu != "10m" or .securityContext.allowPrivilegeEscalation != false) | .name' $(DIR)/$$f.yaml); \
	  [ -z "$$bad" ] || { echo "FAIL $$f: the permission fix without its own resources or security context"; exit 1; }; \
	done
	@# The API password page is off unless switched on.
	@[ "$$($(YQ) 'select(.metadata.name == "cvat-backend-server") | .spec.template.spec.containers[0].env[] | select(.name == "NEBARI_CVAT_API_PASSWORD") | .value' $(DIR)/minimal.yaml)" = "false" ] || { echo "FAIL: NEBARI_CVAT_API_PASSWORD is not false by default"; exit 1; }
	@echo "PASS render checks"
	@# Render guards: each of these must fail with its message.
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="no hostname" WANT="hostname is required" \
	  ARGS="--set global.login.keycloak.url=https://kc --set global.login.groups={/a}"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="no Keycloak URL" WANT="global.login.keycloak.url is required" \
	  ARGS="--set hostname=h --set global.login.groups={/a}"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="no groups, no acknowledgement" WANT="global.login.groups is empty" \
	  ARGS="--set hostname=h --set global.login.keycloak.url=https://kc"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="volumes list without the module" WANT="must keep the login module" \
	  ARGS="$(MINIMAL) --set cvat.cvat.backend.additionalVolumes[0].name=x --set cvat.cvat.backend.additionalVolumes[0].emptyDir.medium=Memory"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="the CVAT chart's ingress" WANT="cvat.ingress.enabled and cvat.traefik.enabled must stay false" \
	  ARGS="$(MINIMAL) --set cvat.ingress.enabled=true"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="the default ServiceAccount" WANT="serviceAccount.create needs a name" \
	  ARGS="$(MINIMAL) --set cvat.cvat.backend.serviceAccount.name=default"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="the backend's account for the other pods" WANT="needs a name of its own: not default, and not the backend's" \
	  ARGS="$(MINIMAL) --set cvat.cvat.serviceAccountName=cvat"
	@$(MAKE) --no-print-directory guard GUARD_DIR=$(DIR) NAME="a group name with a comma" WANT="contains a comma" \
	  ARGS="$(MINIMAL) --set-json 'global.login.adminGroups=[\"/a,b\"]'"
	@$(HELM) template $(RELEASE) $(CHART) -n $(NAMESPACE) --set hostname=h --set global.login.keycloak.url=https://kc \
	  --set global.login.acknowledgeAllUsers=true > /dev/null && echo "PASS guard: acknowledgeAllUsers renders without groups"
	@$(CLEAN)

# One render guard (called by template): the render must fail, with WANT in
# its error.
guard:
	@if $(HELM) template $(RELEASE) $(CHART) -n $(NAMESPACE) $(ARGS) > /dev/null 2> $(GUARD_DIR)/guard.err; then \
	  echo "FAIL guard: $(NAME): rendered"; exit 1; fi
	@grep -q "$(WANT)" $(GUARD_DIR)/guard.err || { echo "FAIL guard: $(NAME): wrong error:"; cat $(GUARD_DIR)/guard.err; exit 1; }
	@echo "PASS guard: $(NAME)"
	@rmdir $(OUT) 2>/dev/null || true

kubeconform:
	$(call render,$(DIR))
	$(KUBECONFORM) -strict -summary -kubernetes-version $(KUBE_VERSION) \
	  -schema-location '$(K8S_SCHEMAS)' -schema-location '$(CRD_SCHEMAS)' \
	  $(DIR)/example.yaml $(DIR)/minimal.yaml
	@$(CLEAN)

test:
	@cd $(ROOT) && for t in tests/test_*.py; do \
	  run=$$(sed -n 's/^# Run: //p' $$t); \
	  [ -n "$$run" ] || { echo "$$t has no run line"; exit 1; }; \
	  echo "== $$t"; sh -c "$$run" || exit 1; \
	done
	@$(CLEAN)

# Re-vendor, then point chart/Chart.yaml at it (appVersion, and the cvat
# dependency's version, which helm dependency update checks against the
# vendored chart) and refresh chart/Chart.lock.
vendor:
	@[ -n "$(CVAT_VERSION)" ] || { echo "usage: make vendor CVAT_VERSION=v2.85.0"; exit 1; }
	HELM=$(HELM) $(ROOT)/scripts/vendor-cvat.sh $(CVAT_VERSION)
	v=$$(sed -n 's/^version: *//p' $(CHART)/charts/cvat/Chart.yaml) && \
	  sed -i.bak -e 's/^appVersion: .*/appVersion: "$(CVAT_VERSION)"/' \
	    -e "/^  - name: cvat$$/,/version:/ s/version: .*/version: $$v/" $(CHART)/Chart.yaml && \
	  rm $(CHART)/Chart.yaml.bak
	$(HELM) dependency update $(CHART)
	@$(CLEAN)

schemas:
	@mkdir -p $(DIR)
	curl -fsSLo $(DIR)/nebariapps.yaml https://raw.githubusercontent.com/nebari-dev/nebari-operator/$(NEBARI_OPERATOR_VERSION)/config/crd/bases/reconcilers.nebari.dev_nebariapps.yaml
	@# Envoy Gateway's CRD files are chart templates: drop the {{ if }} and
	@# {{ end }} lines around each.
	for f in generated/gateway.envoyproxy.io_securitypolicies:securitypolicies \
	         generated/gateway.envoyproxy.io_backendtrafficpolicies:backendtrafficpolicies \
	         standard-gatewayapi-crds:gatewayapi; do \
	  curl -fsSL https://raw.githubusercontent.com/envoyproxy/gateway/$(ENVOY_GATEWAY_VERSION)/charts/gateway-crds-helm/templates/$${f%%:*}.yaml \
	    | sed '/^{{.*}}$$/d' > $(DIR)/$${f##*:}.yaml || exit 1; \
	done
	rm -rf $(ROOT)/dev/schemas
	for f in nebariapps securitypolicies backendtrafficpolicies; do \
	  $(UV) run --no-project -q --with pyyaml python -I $(ROOT)/dev/crd2schema.py $(DIR)/$$f.yaml $(ROOT)/dev/schemas || exit 1; \
	done
	$(UV) run --no-project -q --with pyyaml python -I $(ROOT)/dev/crd2schema.py $(DIR)/gatewayapi.yaml $(ROOT)/dev/schemas HTTPRoute
	@$(CLEAN)
