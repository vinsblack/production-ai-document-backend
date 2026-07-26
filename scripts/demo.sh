#!/usr/bin/env bash
# End-to-end demo against the docker-compose stack.
#
#   docker compose up -d --build
#   ./scripts/demo.sh
#
# Uses the `mock` provider: no API key, no provider cost, deterministic output.
# The transcript of a real run is in docs/demo.md.
set -uo pipefail

API=${API:-http://localhost:8000/api/v1}
EMAIL=${DEMO_EMAIL:-admin@example.com}
PASS=${DEMO_PASSWORD:-demo-password-1234}

pick() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
step() { printf '\n$ # %s\n' "$1"; }

step "0. Stack: PostgreSQL, Redis, API, ARQ worker"
docker compose ps --format '{{.Service}}\t{{.State}}\t{{.Health}}'

step "1. Migrations"
docker compose exec -T api alembic upgrade head 2>&1 | tail -2

step "2. Admin user (there is no public registration endpoint, by design)"
printf '%s\n%s\n' "$PASS" "$PASS" \
  | docker compose exec -T api python -m app.cli create-user --email "$EMAIL" --role admin 2>&1 \
  | grep -viE 'getpasswarning|raw_input|^warning:|password \(minimum|confirm password' | tail -2

step "3. Access token"
TOKEN=$(curl -s -X POST "$API/auth/token" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d "username=$EMAIL&password=$PASS" | pick 'd["access_token"]')
echo "acquired (${#TOKEN} chars): ${TOKEN:0:20}..."

step "4. Build three PDFs, each with a real text layer"
python3 - <<'PY'
def pdf(text, path):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    open(path, "wb").write(bytes(out))

pdf("FATTURA N. 2026-0042 - Fornitore ACME SRL - Totale 122.00 EUR", "/tmp/ok.pdf")
# INVALID_TOTAL lives only inside the text layer: the mock provider can only react
# to it if the PDF was genuinely parsed.
pdf("FATTURA N. 2026-0043 - INVALID_TOTAL - Fornitore ACME SRL", "/tmp/mismatch.pdf")
pdf("", "/tmp/scan.pdf")  # valid PDF, zero glyphs: what a scan looks like
PY
for name in ok mismatch scan; do
  printf '  %-13s %s  %s bytes\n' "$name.pdf" "$(head -c 5 /tmp/$name.pdf)" "$(stat -c%s /tmp/$name.pdf)"
done

submit() {
  curl -s -D /tmp/demo-headers.txt -F "file=@$1;type=application/pdf" \
    -H "Authorization: Bearer $TOKEN" -H "X-Correlation-ID: $2" "$API/documents"
}

await() {
  local job=$1 body status
  for _ in $(seq 1 25); do
    body=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/jobs/$job")
    status=$(echo "$body" | pick 'd["status"]')
    case "$status" in COMPLETED | FAILED | CANCELLED | NEEDS_REVIEW) break ;; esac
    sleep 1
  done
  echo "$body"
}

step "5. Submit the ordinary PDF"
RESPONSE=$(submit /tmp/ok.pdf demo-ok-001)
grep -iE '^HTTP/|^x-correlation-id' /tmp/demo-headers.txt
echo "$RESPONSE" | python3 -m json.tool
DOC=$(echo "$RESPONSE" | pick 'd["document_id"]')
JOB=$(echo "$RESPONSE" | pick 'd["job_id"]')

step "6. Job reaches a terminal state"
await "$JOB" | pick 'json.dumps({k: d[k] for k in ("status","attempt_count","max_attempts","error_code","started_at","completed_at")}, indent=2)'

step "7. Stored result: extraction plus deterministic validation"
curl -s -H "Authorization: Bearer $TOKEN" "$API/documents/$DOC" \
  | pick 'json.dumps({k: d[k] for k in ("status","content_type","size_bytes","provider","extraction_result","validation_result")}, indent=2)'

step "8. Proof the text layer was parsed: a marker present only INSIDE the PDF"
RESPONSE=$(submit /tmp/mismatch.pdf demo-mismatch-001)
DOC=$(echo "$RESPONSE" | pick 'd["document_id"]')
await "$(echo "$RESPONSE" | pick 'd["job_id"]')" > /dev/null
curl -s -H "Authorization: Bearer $TOKEN" "$API/documents/$DOC" \
  | pick 'json.dumps({"document_status": d["status"], "total_returned": d["extraction_result"]["total"], "is_valid": d["validation_result"]["is_valid"], "failed_checks": [c for c in d["validation_result"]["checks"] if not c["passed"]]}, indent=2)'

step "9. A scan (valid PDF, no text layer) fails fast and terminally"
RESPONSE=$(submit /tmp/scan.pdf demo-scan-001)
await "$(echo "$RESPONSE" | pick 'd["job_id"]')" \
  | pick 'json.dumps({k: d[k] for k in ("status","attempt_count","max_attempts","error_code","error_message","next_retry_at")}, indent=2)'
echo "# attempt_count stays at 1 of 3: no retry can create a text layer."

step "10. Append-only audit trail, and readiness"
curl -s -H "Authorization: Bearer $TOKEN" "$API/audit-events?limit=4" \
  | pick 'json.dumps([{"action": i["action"], "created_at": i["created_at"]} for i in (d["items"] if isinstance(d, dict) else d)[:4]], indent=2)'
curl -s "${API%/api/v1}/health/ready" | python3 -m json.tool
