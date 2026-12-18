#!/usr/bin/env bash
# One-shot (container "otel-python-init"): installs the OpenTelemetry packages for every common
# CPython version into the shared otel_python volume, so they work whatever Python your service images use.
# Re-runs are skipped unless tracing/otel-requirements.txt changed.
set -euo pipefail
REQ=/tracing/otel-requirements.txt
STAMP="/otel/.installed-$(sha256sum "$REQ" | cut -c1-16)"
if [[ -f "$STAMP" ]]; then echo "OpenTelemetry packages already installed ($STAMP)."; exit 0; fi
ARCH=$(uname -m)
for V in 3.10 3.11 3.12 3.13 3.14; do
  echo "==> Python $V"
  rm -rf "/otel/site-$V"
  pip install --quiet --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
    --target "/otel/site-$V" --python-version "$V" --implementation cp \
    --platform "manylinux2014_${ARCH}" --platform "manylinux_2_28_${ARCH}" --only-binary=:all: \
    -r "$REQ" || { echo "WARNING: could not install for Python $V (services on that version will run without tracing)"; continue; }
  # Split: OpenTelemetry's own packages go to "first" (placed at the FRONT of sys.path so the whole
  # opentelemetry namespace is one consistent version, even if the image already ships an older
  # opentelemetry-api, e.g. pulled in by FastAPI). Every other library goes to "last" (END of
  # sys.path) so it is only used when the service does not have it - your pinned versions win.
  mkdir -p "/otel/site-$V/first" "/otel/site-$V/last"
  for item in "/otel/site-$V"/*; do
    name=$(basename "$item")
    [[ "$name" == first || "$name" == last ]] && continue
    case "$name" in
      opentelemetry|opentelemetry_*) mv "$item" "/otel/site-$V/first/" ;;
      *) mv "$item" "/otel/site-$V/last/" ;;
    esac
  done
done
rm -f /otel/.installed-*
touch "$STAMP"
echo "OpenTelemetry packages installed."
