FROM node:22-bookworm-slim

ARG CLAUDE_CODE_VERSION=2.1.332
ARG OPENCODE_VERSION=1.4.7
ARG GO_VERSION=1.24.6
ARG NOOL_VERSION=8.0.2
ARG TARGETARCH

RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap ca-certificates curl git procps python3 \
 && rm -rf /var/lib/apt/lists/* \
 && curl -fsSLo /tmp/go.tgz "https://go.dev/dl/go${GO_VERSION}.linux-${TARGETARCH:-amd64}.tar.gz" \
 && tar -C /usr/local -xzf /tmp/go.tgz \
 && rm /tmp/go.tgz \
 && case "${TARGETARCH:-amd64}" in arm64) narch=aarch64 ;; amd64) narch=x86_64 ;; *) exit 2 ;; esac \
 && nfile="nool-${NOOL_VERSION}-community-${narch}-unknown-linux-gnu.tar.gz" \
 && curl -fsSLo /tmp/nool.tgz "https://www.nool.dev/artifacts/${nfile}" \
 && curl -fsSLo /tmp/nool.sha256 "https://www.nool.dev/artifacts/${nfile}.sha256" \
 && echo "$(awk '{print $1}' /tmp/nool.sha256)  /tmp/nool.tgz" | sha256sum -c - \
 && tar -C /usr/local/bin -xzf /tmp/nool.tgz \
 && rm /tmp/nool.tgz /tmp/nool.sha256 \
 && npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
    "opencode-ai@${OPENCODE_VERSION}"

RUN nool telemetry disable >/dev/null

ENV PATH="/usr/local/go/bin:${PATH}" \
    CLAUDE_CODE_USE_BEDROCK=1 \
    AWS_REGION=us-east-1 \
    AWS_DEFAULT_REGION=us-east-1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /work
ENTRYPOINT ["python3", "harness/run_sdd_v3.py"]
