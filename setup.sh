#!/usr/bin/env bash
#
# Interactive installer for the Bale Coffee Bot stack.
#   ./setup.sh           prompts and deploys
#   Re-runs safely (backs up existing runtime.env).
#
set -euo pipefail

RUNTIME_DIR="/opt/data/coding/secure/bale-coffee"
RUNTIME_ENV="${RUNTIME_DIR}/runtime.env"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# ── helpers ──────────────────────────────────────────────────────────────
mask() {                              # "123456:ABCxyz" → "12345***"
  local v="$1"
  if [ "${#v}" -le 5 ]; then echo "***"; return; fi
  echo "${v:0:5}***"
}

generate_hex() {                      # $1 = length (must be even)
  openssl rand -hex "$1" 2>/dev/null || head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'
}

prompt_val() {                        # $1=prompt  $2=default  → stdout
  local prompt="$1" default="$2" answer
  read -rp "$prompt [$default]: " answer
  echo "${answer:-$default}"
}

validate_token() {
  [[ "$1" =~ ^[0-9]+:.+$ ]]
}

validate_admin_ids() {
  local ids="$1" id
  IFS=',' read -ra parts <<< "$ids"
  for id in "${parts[@]}"; do
    id="$(echo "$id" | tr -d ' ')"
    [[ "$id" =~ ^[0-9]+$ ]] || return 1
  done
}

# ── check docker ─────────────────────────────────────────────────────────
command -v docker >/dev/null 2>&1 || { echo "ERROR: docker not found"; exit 1; }

# ── interactive prompts ─────────────────────────────────────────────────
echo "═══════════════════════════════════════════════════"
echo "  ☕ Bale Coffee Bot — Setup"
echo "═══════════════════════════════════════════════════"
echo ""

# Token (required, validated)
while true; do
  read -rp "BALE_BOT_TOKEN (digits:secret): " BALE_BOT_TOKEN
  if validate_token "$BALE_BOT_TOKEN"; then break; fi
  echo "  ✗ Format must be: <digits>:<secret>  (e.g. 123456:ABC-xyz)"
done

# Admin IDs (required, validated)
while true; do
  read -rp "BALE_ADMIN_IDS (comma-separated Bale IDs): " BALE_ADMIN_IDS
  if [ -n "$BALE_ADMIN_IDS" ] && validate_admin_ids "$BALE_ADMIN_IDS"; then break; fi
  echo "  ✗ Must be comma-separated numeric IDs  (e.g. 12345,67890)"
done

# Optional fields with defaults
BALE_PROVIDER_TOKEN="$(prompt_val "BALE_PROVIDER_TOKEN" "WALLET-TEST-1111111111111111")"
BALE_PAYMENT_SANDBOX="$(prompt_val "BALE_PAYMENT_SANDBOX" "true")"
CARD_NUMBER="$(prompt_val "CARD_NUMBER" "")"
CARD_HOLDER="$(prompt_val "CARD_HOLDER" "")"
ADMIN_CONTACT="$(prompt_val "ADMIN_CONTACT" "")"

# POSTGRES_PASSWORD: prompt, auto-generate if empty
read -rp "POSTGRES_PASSWORD (leave empty to auto-generate): " POSTGRES_PASSWORD
if [ -z "$POSTGRES_PASSWORD" ]; then
  POSTGRES_PASSWORD="$(generate_hex 16)"   # 32-char hex
  echo "  → auto-generated POSTGRES_PASSWORD: $(mask "$POSTGRES_PASSWORD")"
fi

# ── backup existing ─────────────────────────────────────────────────────
mkdir -p "$RUNTIME_DIR"
if [ -f "$RUNTIME_ENV" ]; then
  cp "$RUNTIME_ENV" "${RUNTIME_ENV}.bak"
  echo "  ↻ backed up existing runtime.env → runtime.env.bak"
fi

# ── write runtime.env ──────────────────────────────────────────────────
cat > "$RUNTIME_ENV" <<EOF
BALE_BOT_TOKEN=${BALE_BOT_TOKEN}
BALE_ADMIN_IDS=${BALE_ADMIN_IDS}
BALE_PROVIDER_TOKEN=${BALE_PROVIDER_TOKEN}
BALE_PAYMENT_SANDBOX=${BALE_PAYMENT_SANDBOX}
CARD_NUMBER=${CARD_NUMBER}
CARD_HOLDER=${CARD_HOLDER}
ADMIN_CONTACT=${ADMIN_CONTACT}
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
EOF

chmod 0600 "$RUNTIME_ENV"
echo "  ✓ wrote ${RUNTIME_ENV} (mode 0600)"

# ── source and deploy ──────────────────────────────────────────────────
# Source the env into this shell so docker-run-bale.sh can read POSTGRES_PASSWORD
set -a
# shellcheck disable=SC1090
source "$RUNTIME_ENV"
set +a

cd "$SCRIPT_DIR"
echo ""
echo "── deploying stack ──"
./docker-run-bale.sh up

# ── summary ─────────────────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════"
echo "  Setup Complete"
echo "═══════════════════════════════════════════════════"
echo "  BALE_BOT_TOKEN        = $(mask "$BALE_BOT_TOKEN")"
echo "  BALE_ADMIN_IDS        = $(mask "$BALE_ADMIN_IDS")"
echo "  BALE_PROVIDER_TOKEN   = $(mask "$BALE_PROVIDER_TOKEN")"
echo "  BALE_PAYMENT_SANDBOX  = ${BALE_PAYMENT_SANDBOX}"
echo "  CARD_NUMBER           = $(mask "${CARD_NUMBER:-none}")"
echo "  CARD_HOLDER           = ${CARD_HOLDER:-none}"
echo "  ADMIN_CONTACT         = ${ADMIN_CONTACT:-none}"
echo "  POSTGRES_PASSWORD     = $(mask "$POSTGRES_PASSWORD")"
echo "═══════════════════════════════════════════════════"
