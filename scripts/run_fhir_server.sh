#!/bin/sh
# Local setup/testing server. Candidate read-only access is a later harness step.
set -eu
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SERVER_WAR="$PROJECT_ROOT/.runtime/hapi-server/9.0.0-1/main.war"
FHIR_PORT=${CLINICAL_FHIR_PORT:-8088}
FHIR_INSTANCE=${CLINICAL_FHIR_INSTANCE:-fhir-server}
case "$FHIR_PORT" in ''|*[!0-9]*) echo 'Invalid FHIR port' >&2; exit 1;; esac
case "$FHIR_INSTANCE" in ''|*[!a-zA-Z0-9_-]*) echo 'Invalid local instance name' >&2; exit 1;; esac
test -f "$SERVER_WAR" || { echo 'Run python3 scripts/fetch_hapi_server.py first.' >&2; exit 1; }
mkdir -p "$PROJECT_ROOT/.runtime/$FHIR_INSTANCE/data"
cd "$PROJECT_ROOT/.runtime/$FHIR_INSTANCE"
exec java -Xms256m -Xmx2g -jar "$SERVER_WAR" \
  --server.address=127.0.0.1 --server.port="$FHIR_PORT" \
  --spring.datasource.url=jdbc:h2:file:./data/hapi \
  --spring.jpa.properties.hibernate.search.enabled=false \
  --hapi.fhir.fhir_version=R4 \
  --hapi.fhir.server_address="http://127.0.0.1:$FHIR_PORT/fhir"
