#!/bin/sh
set -eu

AWS_REGION="${AWS_REGION:-us-east-1}"
AWS_PROFILE="${AWS_PROFILE:-default}"
BEDROCK_MODEL="${BEDROCK_MODEL:-amazon-bedrock/qwen.qwen3-coder-next}"
IMAGE="${NOOL_BENCH_IMAGE:-nool-bench-bedrock-enterprise:v3}"
LICENSE_CONFIG_VOLUME="${NOOL_LICENSE_CONFIG_VOLUME:-nool-bench-license-v3}"
LICENSE_STATE_VOLUME="${NOOL_LICENSE_STATE_VOLUME:-nool-bench-state-v3}"
# Safe smoke default. A confirmatory run must set an explicitly funded cap.
BENCH_BUDGET_USD="${BENCH_BUDGET_USD:-450}"
REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

unset AWS_BEARER_TOKEN_BEDROCK
if ! AWS_PROFILE="$AWS_PROFILE" aws sts get-caller-identity >/dev/null 2>&1; then
  echo "AWS credentials are missing or expired; refresh them before running." >&2
  exit 3
fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Missing $IMAGE; build the base image, upgrade Nool to Enterprise in an ephemeral container, and copy only the Enterprise binary into this image." >&2
  exit 4
fi
if [ "$(docker run --rm --entrypoint nool "$IMAGE" version --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["edition"])')" != enterprise ]; then
  echo "$IMAGE does not contain the Nool Enterprise binary." >&2
  exit 5
fi

docker run --rm --init \
  --mount "type=bind,src=$REPO,dst=/work" \
  --mount "type=bind,src=${AWS_CONFIG_DIR:-$HOME/.aws},dst=/root/.aws,readonly" \
  --mount "source=$LICENSE_CONFIG_VOLUME,target=/root/.config/nool" \
  --mount "source=$LICENSE_STATE_VOLUME,target=/root/.nool" \
  -e AWS_REGION="$AWS_REGION" -e AWS_DEFAULT_REGION="$AWS_REGION" \
  -e AWS_PROFILE="$AWS_PROFILE" \
  -e AWS_SHARED_CREDENTIALS_FILE=/root/.aws/credentials \
  -e AWS_CONFIG_FILE=/root/.aws/config \
  "$IMAGE" --harness opencode --model "$BEDROCK_MODEL" \
  --budget-usd "$BENCH_BUDGET_USD" "$@"
