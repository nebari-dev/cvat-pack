# CVAT Pack

[CVAT](https://github.com/cvat-ai/cvat) Community (Computer Vision Annotation Tool, MIT) as a Nebari software pack, behind the platform's Keycloak login. A user opens CVAT's hostname, signs in to Keycloak at the Nebari gateway, and lands in CVAT already signed in. Who gets in, who is a CVAT admin, and which organization everyone shares are Keycloak groups, set in values.

It is for Nebari clusters that give a team an annotation tool in its own namespace: one Helm chart, `nebari-cvat-pack`, that a cluster's GitOps repository pins by release tag or commit SHA, with every cluster-specific setting (hostname, Keycloak URL, groups, node placement, storage class, a read-only file share) in values.

## Contents

| Path | What it is |
| --- | --- |
| `chart/` | The `nebari-cvat-pack` chart: the Nebari side (NebariApp, HTTPRoute, SecurityPolicy, BackendTrafficPolicy, NetworkPolicies, Postgres, ServiceAccount, the login module's ConfigMap) |
| `chart/charts/cvat/` | The upstream CVAT Helm chart v2.85.0, vendored from [cvat-ai/cvat](https://github.com/cvat-ai/cvat/tree/v2.85.0/helm-chart) with its own dependencies (`charts/*.tgz`, notices inside each) and CVAT's `LICENSE`, with `patches/` applied |
| `chart/files/nebari_cvat/` | The gateway login module: a Django settings overlay and middleware CVAT loads |
| `patches/` | The changes to the upstream chart, applied in name order: `nodeselector.patch` (a pod `nodeSelector`, `cvat.nodeSelector`, on every CVAT component) and `pod-hardening.patch` (every CVAT container without privilege escalation or capabilities; the frontend, OPA and Kvrocks on an account of their own with no API token; the permission-fix init container with its own resources and security context) |
| `scripts/vendor-cvat.sh` | Re-vendors the CVAT chart from a tag and re-applies `patches/` |
| `tests/` | The login module's tests: no CVAT and no cluster, only `uv` |
| `examples/` | `nebari-values.yaml` (CI renders it) and `argocd-application.yaml` |
| `dev/` | `Makefile` (every check CI runs), `crd2schema.py` and `schemas/` for kubeconform |

One chart, with CVAT as a vendored subchart, because CVAT on Nebari is one unit: the routes, the SecurityPolicy and the NetworkPolicies name CVAT's Services and pods, the login module only works inside CVAT's backend, and the two must change together. One chart is one Argo CD source, one release and one version for a cluster to pin. The CVAT chart stays unmodified apart from `patches/`, in its own directory, so an upgrade is a re-vendor (CI checks that the vendored chart is upstream plus the patches).

## How it works

### Sign-in

1. The NebariApp gives CVAT its hostname, the TLS listener on the Nebari gateway, a Keycloak client (`<namespace>-cvat`) with its Secret `cvat-oidc-client`, the landing-page card, and `cvat-route`, which serves CVAT's UI at `/`. The chart's `cvat-backend` HTTPRoute sends `/api`, `/admin`, `/static`, `/django-rq` and `/profiler` to CVAT's backend on the same listener.
2. The `cvat-oidc` SecurityPolicy covers both routes with one OIDC session: unsigned visitors go to Keycloak, and every request reaches CVAT with the user's access token as `Authorization: Bearer`, replacing anything the client sent. With groups set, the gateway admits only tokens that carry one of them and were issued to this client (`azp`).

   The pack writes this SecurityPolicy itself, with the NebariApp's `auth.enforceAtGateway: false`, because a NebariApp routes every path to one Service and CVAT's API is a second Service on the same hostname. Everything else in the policy (token forwarding, the group and `azp` rules) is what nebari-operator v0.2.0 generates. Once NebariApps take a Service per route ([nebari-operator#237](https://github.com/nebari-dev/nebari-operator/issues/237)), the pack drops its HTTPRoute and SecurityPolicy and lets the operator enforce sign-in.
3. CVAT loads `nebari_cvat.settings` (CVAT's production settings plus a middleware). The middleware verifies the token itself (signature against the realm's keys from the in-cluster Keycloak, issuer, expiry, `azp`, access tokens only), checks the groups again, creates or updates the user, syncs admin rights, adds the organization membership, and starts a CVAT session. CVAT trusts the verified token, not the network path or any header.
4. A CVAT session is accepted only together with a gateway token. Its cookie alone (replayed from inside the cluster, or left in a browser after sign-out) ends the session, so it lives no longer than the Keycloak login behind it.
5. `/api/auth/register` is refused: accounts come from Keycloak. CVAT treats an account with no password and no verified e-mail as an invitation stub, and its registration would let anyone who knows that e-mail set a password on it.
6. Sign out is `/oauth2/logout`, which ends the Keycloak session. CVAT's own Logout ends only CVAT's session; the next page load signs the user straight back in.

The module logs each sign-in (`gateway login: <user> (created=…, admin=…)`), each refusal and each API password change to the server pod's log. An unreachable key set answers 503 "The platform login is unavailable", not 401.

The user is the token's `preferred_username`, and the account's e-mail is copied from the token whether or not Keycloak marks it verified. That is sound while the realm keeps "Edit username" off (Keycloak's default), so a user cannot rename themselves into another account.

Keycloak is reached two ways: the browser uses the public URL (`global.login.keycloak.url`) for the sign-in and sign-out pages, and the gateway and CVAT use the in-cluster URL (`internalURL`) for tokens and the realm's keys. The token's issuer is the public URL. The SecurityPolicy names both endpoints, so Envoy Gateway never runs OIDC discovery; its `provider.issuer` is the public https URL, as the nebari-operator writes it. Envoy Gateway v1.9.1 and later reject an http issuer at translation: the policy is applied but goes `Accepted=False`, and its routes fail closed.

This is a gateway login written for Nebari, not a CVAT feature. It uses no CVAT Enterprise code, image, license key or feature.

### Who gets in

`global.login.groups` lists the Keycloak groups admitted, as full paths (`/team-a`; no commas, which the render refuses because CVAT receives the list comma-joined). Three places enforce it: the SecurityPolicy refuses everyone else at the gateway, the login module checks the forwarded token again, and the landing card shows to those groups only. An empty list admits every user of the realm, and the render fails unless `global.login.acknowledgeAllUsers: true` says that is intended.

### Admins

Members of `global.login.adminGroups` are CVAT admins. Admin rights follow the Keycloak token both ways: the login module sets or clears admin at every sign-in and whenever the token's groups change (the gateway refreshes the token every few minutes), so leaving the group takes effect within minutes, and a promotion made inside CVAT lasts only until that user's next sign-in. With no admin groups, the instance has no CVAT admin.

### Organization

With `global.login.organization.slug` set, every user joins that organization on first sign-in, with `organization.role` (default `maintainer`), so everyone in it sees and edits every project and task. The role is set only when the membership is created; a CVAT admin can change it later. Only CVAT admins can create further organizations. The UI opens in the user's personal workspace: switch to the organization once, top right, so tasks land where the team sees them.

### API password

Off by default. Scripts that call `POST /api/auth/login` need a CVAT username and password, and accounts made by the gateway login have no usable password. With `global.login.apiPassword.enabled: true`, a user generates one at `https://<hostname>/api/nebari/api-password` (256 random bits, shown once, never chosen); off, that path is not served. Every public path goes through the Keycloak login, so the password works only from inside the cluster, against `cvat-backend-service:8080`, from pods the NetworkPolicies admit (`apiClients`, plus whatever the namespace's own policies allow in).

Scripts that can send a token need no password: CVAT's own access tokens (`Authorization: Bearer <prefix>.<secret>`), which a signed-in user creates in CVAT, work the same way from inside the cluster, with the page off.

Credentials that outlive leaving the admitted groups: an API password, the REST token `/api/auth/login` hands out for it, a CVAT access token, and any session started with them. Inside the cluster they keep working, with the rights the account had at its last gateway sign-in. Turning the page off does not revoke passwords already made. To cut an account off, deactivate it in CVAT's admin or with `manage.py shell` in the server pod; the login never reactivates it.

### Connected file share

CVAT's "Connected file share" lists files under `/home/django/share` on the backend pods. To offer a team's data there, mount a read-only claim made outside this chart (an S3 bucket through the [Mountpoint for Amazon S3 CSI driver](https://github.com/awslabs/mountpoint-s3-csi-driver), an NFS export, a cloud file share) at a folder under that root. `examples/nebari-values.yaml` shows it:

- Add the volume and its mount to `cvat.cvat.backend.additionalVolumes` and `additionalVolumeMounts`, `readOnly: true`. Helm replaces a list you set, so copy the chart's entries (the login module) first and add yours after them; the render fails if they go missing.
- The backend's init container runs `chmod -R 777` on `cvat.cvat.backend.permissionFix.paths`. The chart narrows these to the data volume, so the share is never walked: a read-only or object-store mount refuses `chmod`, and no backend pod would start.
- When the mount needs a cloud identity, give it to the backend's ServiceAccount (`cvat` by default, used by the server, every worker and the migration Job, with no token mounted): `serviceAccount.annotations` for IRSA or GKE Workload Identity, or an EKS Pod Identity association for `<namespace>/cvat`. Grant it read only. Pod Identity credentials reach only pods started after the association exists: if it is added later, restart the backend (`kubectl -n <namespace> rollout restart deploy -l app=cvat-app,tier=backend`).

Users then pick Create task, Select files, Connected file share. "Copy data" (advanced, off by default) decides where the media lives:

- **Off:** the task references the files in place. CVAT builds chunks from them on demand and caches them for a day. A file overwritten or deleted later changes or breaks the task.
- **On:** CVAT copies the files into its own data volume when the task is created.

Archives (zip, pdf) are always extracted into the data volume. Nothing writes to the share.

CVAT's own "cloud storage" feature is no substitute: it needs static keys (an access key, an account key or a service account key file) stored in CVAT, and it cannot use the pod's workload identity.

### Network

Every pod of the release is selected by an ingress policy, so it accepts only what a policy admits: the backend's 8080 from the gateway, OPA and `apiClients`; the UI's 8000 from the gateway and `frontendClients`; OPA, Kvrocks, Redis and Postgres from the backend pods. `cvat-catch-all-deny-ingress` covers the rest of CVAT's own pods (`app: cvat-app`) and nothing else in the namespace, so the chart can share a namespace with other apps. The gateway's pods are found by `gateway.namespace` and the `gateway.envoyproxy.io/owning-gateway-name: <gateway.name>` label.

## Prerequisites

- A Nebari cluster with the [nebari-operator](https://github.com/nebari-dev/nebari-operator) v0.2.0 or later (NebariApp `auth.enforceAtGateway`), Envoy Gateway as its gateway, and Keycloak. The chart's objects are schema-checked against nebari-operator v0.2.0 and Envoy Gateway v1.9.4, and the same render validates against Envoy Gateway v1.6.2.
- Access tokens for the NebariApp's client carry a `groups` claim with full group paths (Nebari's default `groups` client scope does).
- The CVAT server pods reach the in-cluster Keycloak (`internalURL`) for the realm's keys. If Keycloak's namespace restricts ingress, admit pods labelled `app: cvat-app, tier: backend, component: server` from CVAT's namespace.
- The namespace carries `nebari.dev/managed: "true"`. The nebari-operator ignores a NebariApp anywhere else, and the backend pods then wait forever for the `cvat-oidc-client` Secret.
- The namespace admits Pod Security `baseline` pods: the backend's permission-fix init container runs as root to fix the data volume's permissions (with only `DAC_OVERRIDE` and `FOWNER`). Every other container in the release meets `restricted`.
- amd64 nodes: `cvat/server` is published for amd64 only.
- Argo CD with Server-Side Apply, or Helm 3.

## Before the first sync

Create the Secrets in CVAT's namespace. Their names follow the Helm release name (`cvat` here); values are generated in place and never printed:

```bash
ns=<namespace>
kubectl -n "$ns" create secret generic cvat-postgres-secret \
  --from-literal=username=cvat --from-literal=database=cvat \
  --from-literal=password="$(openssl rand -hex 24)"
kubectl -n "$ns" create secret generic cvat-redis-secret \
  --from-literal=password="$(openssl rand -hex 24)"
kubectl -n "$ns" create secret generic cvat-kvrocks-secret \
  --from-literal=password="$(openssl rand -hex 24)"
```

The chart does not generate them because Argo CD renders with `helm template`, where a generated password would change on every render. `cvat-oidc-client` comes from the nebari-operator. Postgres reads `cvat-postgres-secret` only on its first start; rotating it later means changing the role's password in Postgres too. Nothing backs these Secrets up: if `cvat-postgres-secret` is lost, create a new one and reset the role's password inside Postgres to match (Redis and Kvrocks read theirs at every start: a new Secret, then restart them and the backend).

If you use a connected file share, create its claim first: the backend pods stay `ContainerCreating` until it is bound.

## Installing

### From a cluster's GitOps repository (Argo CD)

Point an Application at a release tag (`nebari-cvat-pack-<version>`) or a commit SHA, `path: chart`, release name `cvat`. [`examples/argocd-application.yaml`](examples/argocd-application.yaml) is a complete one:

```yaml
spec:
  # The project nebari-infrastructure-core makes for apps; its default project allows no source repositories.
  project: nebari-apps
  source:
    repoURL: https://github.com/nebari-dev/cvat-pack.git
    targetRevision: nebari-cvat-pack-0.1.0-alpha.1
    path: chart
    helm:
      releaseName: cvat
      valuesObject:
        hostname: cvat.example.com
        global:
          login:
            groups: ["/team-a"]
            adminGroups: ["/team-a-cvat-admins"]
            organization: {slug: team-a, name: Team A}
            keycloak:
              url: https://keycloak.example.com
```

Keep from the example:

- `argocd.argoproj.io/compare-options: ServerSideDiff=true`. Without it, `ServerSideApply=true` reports the fields the API server defaults into the `cvat-backend` HTTPRoute as drift; the Application stays OutOfSync and every sync reruns the migration Job.
- `ServerSideApply=true`, `SkipDryRunOnMissingResource=true` and `RespectIgnoreDifferences=true`, and the `ignoreDifferences` on the StatefulSets' `volumeClaimTemplates` and the data claim's `volumeName`.

The migration Job (`cvat-backend-initializer-r1`) is an Argo CD Sync hook, recreated on every sync; migrations are idempotent. On a first install the backend pods may restart until it has finished.

### From the Helm repository

Each release is also published to `oci://quay.io/nebari/charts/nebari-cvat-pack` (signed; see [SECURITY.md](SECURITY.md#verifying-releases)). In an Application:

```yaml
spec:
  source:
    repoURL: quay.io/nebari/charts
    chart: nebari-cvat-pack
    targetRevision: 0.1.0-alpha.1
    helm:
      releaseName: cvat
```

On Argo CD older than 3.1, also register the registry as a Helm OCI repository (a Secret labelled `argocd.argoproj.io/secret-type: repository` with `type: helm`, `enableOCI: "true"`, `url: quay.io/nebari/charts`). The same versions are in the Nebari Helm repository, `repoURL: https://raw.githubusercontent.com/nebari-dev/helm-repository/gh-pages/`, which needs no such Secret.

Or with Helm: `helm install cvat oci://quay.io/nebari/charts/nebari-cvat-pack --version 0.1.0-alpha.1 -n <namespace> -f values.yaml`.

## Values

Required: `hostname`, `global.login.keycloak.url`, and `global.login.groups` (or `global.login.acknowledgeAllUsers: true`). The upstream CVAT chart's values sit under `cvat:`, so its own `cvat:` block is `cvat.cvat` here. [`chart/values.yaml`](chart/values.yaml) documents every default; [`examples/nebari-values.yaml`](examples/nebari-values.yaml) is a complete cluster example.

| Value | Default | What it does |
| --- | --- | --- |
| `hostname` | required | CVAT's public hostname |
| `global.login.keycloak.url` | required | Keycloak's public https URL: sign-in and sign-out pages, and the tokens' issuer |
| `global.login.keycloak.internalURL` | Nebari's Keycloak Service | Keycloak from inside the cluster, for tokens and the realm's keys; empty uses `url` |
| `global.login.keycloak.realm` | `nebari` | The realm |
| `global.login.groups` | `[]` | Groups admitted (full paths), at the gateway, in CVAT and for the landing card |
| `global.login.acknowledgeAllUsers` | `false` | Required to render with no groups, which admits every user of the realm |
| `global.login.adminGroups` | `[]` | Groups whose members are CVAT admins |
| `global.login.organization.slug`, `.name`, `.role` | `""`, the slug, `maintainer` | The organization every user joins, and the role they join with |
| `landingPage` | enabled, "CVAT", Data Science | The NebariApp's `landingPage`, as is |
| `gateway.name`, `gateway.namespace` | `nebari-gateway`, `envoy-gateway-system` | The gateway whose pods the NetworkPolicies admit |
| `apiClients` | `[]` | NetworkPolicy `from` entries admitted to the backend API (8080) |
| `frontendClients` | `[]` | NetworkPolicy `from` entries admitted to the UI (8000), such as the landing page's health check |
| `global.login.apiPassword.enabled` | `false` | Serve the [API password](#api-password) page |
| `serviceAccount.create`, `.annotations` | `true`, `{}` | Create the two ServiceAccounts, neither mounting a token: the backend's (`cvat.cvat.backend.serviceAccount.name`, default `cvat`; `.annotations` go here) and the one the frontend, OPA, Kvrocks and Postgres share (`cvat.cvat.serviceAccountName`, default `cvat-services`) |
| `postgres.enabled` | `true` | Postgres on the official image; `false` to use your own (`cvat.postgresql.external`) |
| `postgres.storageClassName`, `.size`, `.resources` | cluster default, `5Gi` | Postgres's volume and sizing |
| `postgres.nodeSelector`, `.tolerations` | `cvat.cvat.nodeSelector`, `[]` | Postgres's placement |
| `cvat.cvat.nodeSelector` | `kubernetes.io/arch: amd64` | Every CVAT pod's node selector (the patch); maps merge, so yours is added to it |
| `cvat.cvat.{backend,frontend,opa,kvrocks}.tolerations` | `[]` | Tolerations, per component (upstream values) |
| `cvat.redis.master.nodeSelector`, `.tolerations` | `kubernetes.io/arch: amd64`, `[]` | Redis's placement (the Bitnami subchart's own values) |
| `cvat.cvat.backend.defaultStorage` | `20Gi`, `ReadWriteOnce`, cluster default class | CVAT's data volume (`storageClassName` to set the class) |
| `cvat.cvat.kvrocks.defaultStorage`, `cvat.redis.master.persistence` | `5Gi`, `2Gi` | The cache and queue volumes (`storageClassName`, `storageClass`) |
| `cvat.cvat.backend.additionalVolumes`, `additionalVolumeMounts` | the login module | Where a connected file share goes ([Connected file share](#connected-file-share)) |
| `cvat.cvat.backend.extensionEnv` | the login module's settings | A map: entries you add merge with the chart's |
| `cvat.cvat.containerSecurityContext` | no privilege escalation, all capabilities dropped, `RuntimeDefault` seccomp | Added to every CVAT container's `securityContext` (the hardening patch) |
| `cvat.cvat.backend.permissionFix.resources`, `.securityContext` | `10m`/`16Mi`, limit `64Mi`; root with `DAC_OVERRIDE` and `FOWNER` only | The backend's permission-fix init container (the hardening patch; upstream gives it the server's resources) |
| `cvat.cvat.backend.tag`, `cvat.cvat.frontend.tag`, `cvat.cvat.opa.tag`, `cvat.cvat.kvrocks.tag`, `cvat.cvat.backend.permissionFix.tag`, `cvat.redis.image.digest`, `postgres.image` | pinned by digest | Image pins, all from Docker Hub |
| `cvat.cvat.backend.server.resources`, `.worker.<queue>.resources`, `.initializer.resources`, `cvat.cvat.{frontend,opa,kvrocks}.resources`, `cvat.redis.master.resources` | sized for one team | Requests and limits |

With the defaults, one instance requests 0.83 vCPU and 4.4 GiB of memory, with memory limits adding up to 25.3 GiB (no container has a CPU limit). While the migration Job runs (each sync), add 0.1 vCPU, 0.5 GiB and 2 GiB of limits. These are what the scheduler and a namespace quota count: an init container counts only when it asks for more than its pod's containers, and the permission fix asks for less.

The chart turns off the CVAT chart's Ingress and Traefik (the render fails if they are on), Nuclio, analytics (ClickHouse, Grafana, Vector; its Grafana ships anonymous admin) and its bundled Postgres.

## Checks after a sync

| Check | How | Expect |
| --- | --- | --- |
| Argo CD | the Application | Synced and Healthy; no sync starts on a commit that does not touch it |
| Pods and storage | `kubectl -n <ns> get pods,pvc -o wide` | every CVAT pod Running on the intended nodes; the claims Bound |
| Route | `kubectl -n <ns> get httproute cvat-backend -o yaml` | Accepted on `tls-cvat-<ns>` |
| Login | a member of an admitted group opens the hostname in a private window | Keycloak, then CVAT signed in, a member of the organization (`/api/users/self`) |
| Gating | a user outside the groups | 403 from the gateway; no CVAT user created |
| Forged token in-cluster | from a pod admitted to 8080, a self-signed or `alg=none` JWT to `cvat-backend-service:8080` | 401 |
| Session cookie alone | from that pod, `curl -b sessionid=<a browser session's cookie> http://cvat-backend-service:8080/api/users/self` | 401, and the browser's next request signs in again |
| Registration | `POST /api/auth/register` | 403 |
| NetworkPolicy | from a pod not admitted, `curl cvat-backend-service.<ns>:8080` | timeout |
| Share | `kubectl -n <ns> exec deploy/cvat-backend-server -c cvat-backend -- ls /home/django/share/<folder>` | the share's top level; `touch` there fails with "Read-only file system" |
| A task | create a task from the share, annotate, export, download | the export downloads whole, also when it takes more than 15 s |
| Landing card | the landing page, as a member | the CVAT card shows a status |

## Backups

CVAT keeps its state on four claims: `data-cvat-postgres-0` (every annotation, users, organizations), `cvat-backend-data` (uploads, copied media, exports, backups), Redis (queues) and Kvrocks (caches). Snapshot them with your platform's volume backups; the first two matter most. Postgres keeps data and WAL on one volume, so a crash-consistent snapshot recovers as after a power cut. Test a restore of `data-cvat-postgres-0` before users rely on CVAT. `cvat-backend-data` carries `helm.sh/resource-policy: keep`, and the StatefulSets' claims outlive them, so removing the release or the Application leaves all four. The Secrets from [Before the first sync](#before-the-first-sync) are not in any of them.

## Upgrading CVAT

1. `make -C dev vendor CVAT_VERSION=v<X>`: re-vendors `chart/charts/cvat` from that tag with its dependencies, re-applies `patches/`, and sets `appVersion` and the `cvat` dependency's version in `chart/Chart.yaml`. If a patch no longer applies, regenerate it against the new chart with the patches before it applied: copy the patched `templates` to `a/templates` and `b/templates`, make the change in `b/`, and `diff -ruN a b > patches/<name>.patch`; then run the target again.
2. Update the image pins in `chart/values.yaml`: `cvat/server` and `cvat/ui` (tag and digest, e.g. from `crane digest cvat/server:v<X>`) and any image the new chart bumps (OPA, Kvrocks, Redis). Check the new digests pull through the cluster's egress.
3. Set the tests' run lines (`# Run:` in `tests/*.py`) to the new image's Django, PyJWT and Django REST framework versions (`cvat/requirements/base.txt` at the tag), and run `make -C dev test`. The login module relies on PyJWT's key-set cache and refetch cooldown, on `/api/auth/register` being CVAT's only registration path, and on the names it imports from CVAT (`cvat.settings.production`, `cvat.urls`, `cvat.apps.organizations.models`, `IAM_ADMIN_ROLE`, `IAM_DEFAULT_ROLE`).
4. Check that the share still works the same way: the share root (`SHARE_ROOT` in `cvat/settings/base.py`), `permissionFix` in the chart's `_helpers.tpl`, and `serviceAccount.name` on every backend workload. If a new image changes its user, check its containers still start with every capability dropped.
5. `make -C dev all`, render a cluster's values before and after and diff them, and read CVAT's release notes for settings changes: `nebari_cvat.settings` imports CVAT's production settings and adds to them.
6. Bump the chart's `version` ([Releasing](#releasing)). Upgrade a test cluster first.

Renovate does not track these pins (the chart is vendored, and its `image` and `tag` values are not a shape Renovate reads), so upgrades and CVE fixes are by hand.

## Changing the login module

The login module's ConfigMap is outside the CVAT chart, so a change to it alone does not roll the backend. The backend pods carry the module's hash as an annotation (`cvat.cvat.backend.annotations` in `chart/values.yaml`). After changing a file in `chart/files/nebari_cvat/`, run `make -C dev test`, then put the first 16 hex characters of `cat chart/files/nebari_cvat/*.py | shasum -a 256` there (`tests/test_module_hash.py` prints the value and fails while it is stale). The sync then restarts the server and the workers with the new module.

## Releasing

Bump `version` in `chart/Chart.yaml` and merge to `main`. The release workflow ([`.github/workflows/release.yaml`](.github/workflows/release.yaml), the shared [pack-release workflow](https://github.com/nebari-dev/.github/blob/main/.github/workflows/pack-release.yaml)) tags `nebari-cvat-pack-<version>`, creates a GitHub Release with the packaged chart, and opens a PR against [nebari-dev/helm-repository](https://github.com/nebari-dev/helm-repository), which publishes to `quay.io/nebari/charts` once merged. Versions follow [EffVer](https://jacobtomlinson.dev/effver/): before 1.0, a change that needs work from consumers bumps the middle number, a drop-in change the last.

## Development

`make -C dev all` runs what CI runs ([`lint.yaml`](.github/workflows/lint.yaml), [`test.yaml`](.github/workflows/test.yaml)); it needs Helm, yq v4, kubeconform and uv.

- `lint`: `helm lint` with the example values and with the minimal ones.
- `template`: renders both and checks them (images pinned by digest, the node selector on every pod, the login module, account and read-only share on every backend workload, one group list at the gateway and in CVAT, no pod on the namespace's default account, the hardened security context on every CVAT container, the permission fix's own resources, the API password page off), then makes each render guard fail with its message.
- `kubeconform`: both renders, `-strict`, against Kubernetes 1.34.0 schemas and the CRD schemas in `dev/schemas` (nebari-operator v0.2.0, Envoy Gateway v1.9.4 and its Gateway API CRDs; `make -C dev schemas` regenerates them).
- `test`: the login module's tests, each by its own `# Run:` line: `test_verify.py` (forged, expired, wrong-client, ID and refresh tokens, `alg=none`, algorithm confusion, rotated keys), `test_middleware.py` (sessions, the group gate, the admin sync, the register block), `test_api_password.py` (the API password page, with real CSRF checks), `test_settings.py` (the settings overlay), `test_module_hash.py` (the hash in `chart/values.yaml`).

CI also packages the chart the way the release does, and re-vendors CVAT from `appVersion` to check that `chart/charts/cvat` is upstream plus `patches/`.

## Security

Report vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes.

- CVAT trusts only a token it has verified itself, against the realm's keys, for this instance's client. The gateway's group rule is the first gate, not the only one.
- Within the cluster, only the gateway, OPA and `apiClients` reach the backend's port; a catch-all policy denies every other ingress to CVAT's pods.
- The Secrets are created in the namespace, never in Git or in values; the chart reads them by name.
- No pod runs on the namespace's `default` ServiceAccount, and none mounts a Kubernetes API token: the backend has `cvat`, the frontend, OPA, Kvrocks and Postgres share `cvat-services`, and Redis has its own.
- Every container runs as non-root with no privilege escalation, all capabilities dropped and the `RuntimeDefault` seccomp profile, except the backend's permission-fix init container: it runs as root, with only `DAC_OVERRIDE` and `FOWNER`, to open the data volume to CVAT's user. That container is why the namespace needs Pod Security `baseline`.
- Every image is pinned by digest. Analytics stays off: its Grafana ships anonymous admin.
- CVAT's user is the token's `preferred_username`, and its e-mail is copied without checking `email_verified`. Keep the realm's "Edit username" off (Keycloak's default), or a user could rename themselves into another account.
- Leaving an admitted group closes the browser path within minutes, but not an API password, REST token or CVAT access token used in-cluster: deactivate the account ([API password](#api-password)).

## Limitations

- No serverless auto-annotation: Nuclio, which CVAT uses for it, stays off.
- CVAT's built-in cloud storage needs static keys stored in CVAT and cannot use workload identity. Offer data through a [connected file share](#connected-file-share) instead.
- One CVAT per namespace: the NebariApp and the chart's objects have fixed names.
- The public gateway only: the NebariApp's `gateway: public` is fixed; `gateway.name` and `gateway.namespace` only tell the NetworkPolicies where the gateway's pods are.
- Pod Security `baseline`, not `restricted`: the backend's permission-fix init container runs as root.
- The data volume is ReadWriteOnce by default, so every backend pod runs on one node: a node loss is an outage until the pods start again on another node in the volume's zone. ReadWriteMany storage lifts this (`cvat.cvat.backend.defaultStorage.accessModes` and `affinity: {}`).
- amd64 only.
- No install without the nebari-operator: the login depends on the NebariApp's Keycloak client and the Nebari gateway.
- The `cvat.cvat.backend` lists replace the chart's when set: copy the login module's entries into yours (the render fails otherwise).
- Upgrades and CVE fixes are by hand ([Upgrading CVAT](#upgrading-cvat)).

## License

This repository is licensed under the Apache License 2.0 ([LICENSE](LICENSE)). The vendored CVAT chart in `chart/charts/cvat` is CVAT's, under the MIT license ([chart/charts/cvat/LICENSE](chart/charts/cvat/LICENSE)), and each of its subcharts carries its own license in its archive.
