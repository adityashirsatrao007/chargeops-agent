#!/usr/bin/env bash
# Deploy to Google Cloud Run. Usage: PROJECT_ID=my-project ./deploy/cloudrun.sh
# Needs the gcloud CLI, signed in, and a project with billing turned on.
set -euo pipefail
cd "$(dirname "$0")/.."

: "${PROJECT_ID:?Set PROJECT_ID to your Google Cloud project id}"
REGION="${REGION:-us-central1}"
LLM_BASE_URL="${LLM_BASE_URL:-https://api.groq.com/openai/v1}"
LLM_MODEL="${LLM_MODEL:-openai/gpt-oss-20b}"
SERVICE=chargeops-agent
ACCOUNT="chargeops-run@$PROJECT_ID.iam.gserviceaccount.com"
g() { gcloud --project "$PROJECT_ID" --quiet "$@"; }

g services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com

# The app gets its own identity, which can read two secrets and nothing else.
g iam service-accounts describe "$ACCOUNT" >/dev/null 2>&1 ||
  g iam service-accounts create chargeops-run

# Secrets are typed at a hidden prompt, so they never appear in shell history or in the repo.
for secret in chargeops-llm-key chargeops-app-password; do
  if ! g secrets describe "$secret" >/dev/null 2>&1; then
    read -rsp "Value for $secret: " value && echo
    [ -n "$value" ] || { echo "$secret cannot be empty" >&2; exit 1; }
    g secrets create "$secret" --replication-policy automatic
    printf %s "$value" | g secrets versions add "$secret" --data-file=-
  fi
  g secrets add-iam-policy-binding "$secret" --member "serviceAccount:$ACCOUNT" \
    --role roles/secretmanager.secretAccessor >/dev/null
done

# One instance at most: conversations are kept in memory, and it caps the cost.
g run deploy "$SERVICE" --source . --region "$REGION" --service-account "$ACCOUNT" \
  --allow-unauthenticated --min-instances 0 --max-instances 1 --memory 512Mi --timeout 300 \
  --set-env-vars "LLM_BASE_URL=$LLM_BASE_URL,LLM_MODEL=$LLM_MODEL" \
  --set-secrets "LLM_API_KEY=chargeops-llm-key:latest,APP_PASSWORD=chargeops-app-password:latest"
