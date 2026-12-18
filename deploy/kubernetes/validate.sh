#!/usr/bin/env sh
# Render every overlay and validate it against the Kubernetes API schemas. Uses pinned
# container images, so it needs only Docker:
#   sh deploy/kubernetes/validate.sh
set -eu
cd "$(dirname "$0")"
KUSTOMIZE=registry.k8s.io/kustomize/kustomize:v5.4.3
KUBECONFORM=ghcr.io/yannh/kubeconform:v0.6.7

# grants.sql is duplicated because kustomize cannot read outside its directory.
cmp -s ../db/grants.sql base/grants.sql || { echo "base/grants.sql differs from deploy/db/grants.sql"; exit 1; }

mkdir -p rendered
for overlay in dev staging prod; do
  MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd):/k:ro" "$KUSTOMIZE" build "/k/overlays/$overlay" > "rendered/$overlay.yaml"
  printf '%-8s ' "$overlay"
  MSYS_NO_PATHCONV=1 docker run --rm -i "$KUBECONFORM" -strict -summary -kubernetes-version 1.30.0 - < "rendered/$overlay.yaml"
done
