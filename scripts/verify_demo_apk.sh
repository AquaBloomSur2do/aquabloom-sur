#!/usr/bin/env bash
# Verificación post-despliegue para la demo de la APK de 4to año.
# Uso (la contraseña NO queda en el historial si se pide con read -s):
#   export API=https://api-aquabloom-sur.inf.uct.cl
#   export DEMO_EMAIL=apk4to@demo.aquabloom.cl
#   read -rs DEMO_PASSWORD && export DEMO_PASSWORD
#   export EXPECTED_COMMIT=<sha corto de main>      # opcional
#   export SAMPLE_ID=<sample_id de "Demo APK - Laguna Norte" (salida de scripts/seed_demo_sintetico.py)>
#   export SKIP_WRITE=1                            # opcional: solo lecturas (no crea la observación)
#   bash scripts/verify_demo_apk.sh
#
# OJO: sin SKIP_WRITE=1, el paso 7 hace un POST /api/v1/observations REAL: cada corrida
# crea UNA observación sintética nueva en la base de destino (producción incluida).
set -euo pipefail
: "${API:?Define API}" "${DEMO_EMAIL:?Define DEMO_EMAIL}" "${DEMO_PASSWORD:?Define DEMO_PASSWORD}"
API="${API%/}"
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
step() { printf '\n== %s\n' "$*"; }

step "1. GET /api/v1/version y /api/v1/health"
commit=$(curl -fsS "$API/api/v1/version" | json 'd["commit"]')
echo "commit desplegado: $commit"
if [ -n "${EXPECTED_COMMIT:-}" ] && [ "$commit" != "$EXPECTED_COMMIT" ]; then
  echo "ERROR: se esperaba $EXPECTED_COMMIT"; exit 1
fi
curl -fsS "$API/api/v1/health" | json '(d["status"], d["database"]["status"], d["database"]["engine"])'

step "2. POST /auth/login"
TOKEN=$(python3 -c 'import json,os; print(json.dumps({"email": os.environ["DEMO_EMAIL"], "password": os.environ["DEMO_PASSWORD"]}))' \
  | curl -fsS -X POST "$API/auth/login" -H 'Content-Type: application/json' --data-binary @- \
  | json 'd["access_token"]')
AUTH=(-H "Authorization: Bearer $TOKEN")
curl -fsS "$API/auth/me" "${AUTH[@]}" | json '(d["email"], [(m["role"], m["organization"]["name"], m["organization"]["id"]) for m in d.get("memberships") or []])'
ORG_ID=$(curl -fsS "$API/auth/me" "${AUTH[@]}" \
  | json '[m["organization"]["id"] for m in d["memberships"] if m["organization"]["name"].startswith("Demo APK")][0]')
echo "X-Organization-ID: $ORG_ID"

step "3. GET /api/v1/lakes (sin geom)"
LAKE_NAME="${LAKE_NAME:-Demo APK - Laguna Norte}"   # el lago de SAMPLE_ID
LAKE_ID=$(curl -fsS "$API/api/v1/lakes?text=Demo&limit=100" \
  | LAKE_NAME="$LAKE_NAME" json '[l["id"] for l in d["items"] if l["name"] == __import__("os").environ["LAKE_NAME"]][0]')
echo "lago: $LAKE_NAME ($LAKE_ID)"
curl -fsS "$API/api/v1/lakes?text=Demo&limit=100" | json '[(l["name"], "geom" in l) for l in d["items"]]'

step "4. GET /api/v1/lakes/{id} (geom Polygon [lon, lat] cerrado)"
curl -fsS "$API/api/v1/lakes/$LAKE_ID" | json '(d["geom"]["type"], d["geom"]["coordinates"][0][0], d["geom"]["coordinates"][0][0] == d["geom"]["coordinates"][0][-1])'

step "5. GET /api/v1/lakes/{id}/stations (point [lon, lat])"
curl -fsS "$API/api/v1/lakes/$LAKE_ID/stations" | json '[(s["code"], s["point"]) for s in d]'

step "6. GET /api/v1/lakes/{id}/estimates"
curl -fsS "$API/api/v1/lakes/$LAKE_ID/estimates" "${AUTH[@]}" | json '(len(d["items"]), d["model_status"], [(i["point_id"], i["value"], i["unit"]) for i in d["items"]])'

step "7. POST y GET /api/v1/observations (con X-Organization-ID)"
SCENE_ID=$(curl -fsS "$API/api/v1/lakes/$LAKE_ID/scenes?start_date=2015-06-23&end_date=$(date +%F)" "${AUTH[@]}" \
  | json 'd["items"][0]["id"]')
echo "scene_id: $SCENE_ID"
# La muestra sale de la semilla (no hay GET /samples en PostgreSQL todavía): debe ser de LAKE_NAME.
: "${SAMPLE_ID:?Define SAMPLE_ID con un sample_id de este lago (salida de la semilla)}"
if [ "${SKIP_WRITE:-0}" = "1" ]; then
  echo "SKIP_WRITE=1: se omite el POST (solo lectura)."
else
  body=$(printf '{"scene_id":"%s","sample_id":"%s","bands":{"B04":0.081,"B05":0.112},"spectral_index":"NDCI","index_value":0.161,"unit":"adimensional","quality":"OPTIMA"}' "$SCENE_ID" "$SAMPLE_ID")
  curl -fsS -X POST "$API/api/v1/observations" "${AUTH[@]}" -H "X-Organization-ID: $ORG_ID" \
    -H 'Content-Type: application/json' -d "$body" | json '("201 (crea 1 observación sintética)", d["id"], d["spectral_index"], d["quality"])'
fi
curl -fsS "$API/api/v1/observations?scene_id=$SCENE_ID&sample_id=$SAMPLE_ID" "${AUTH[@]}" -H "X-Organization-ID: $ORG_ID" \
  | json '("observaciones:", len(d))'

step "OK: flujo completo de la APK verificado."
