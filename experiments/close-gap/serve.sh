#!/usr/bin/env bash
# Fetches a model and its server, checks both, and serves the model on this machine alone.
# usage: serve.sh <model address> <model SHA-256> [server options], with SERVER_URL, SERVER_SHA256 and RUNNER_TEMP set
set -euo pipefail
mkdir -p "$RUNNER_TEMP/server"
curl -fsSL --proto-redir =https --retry 3 -o "$RUNNER_TEMP/server.tar.gz" "$SERVER_URL"
curl -fsSL --proto-redir =https --retry 3 -o "$RUNNER_TEMP/model.gguf" "$1"
echo "$SERVER_SHA256  $RUNNER_TEMP/server.tar.gz" | sha256sum -c
echo "$2  $RUNNER_TEMP/model.gguf" | sha256sum -c
tar -xzf "$RUNNER_TEMP/server.tar.gz" -C "$RUNNER_TEMP/server"
server=$(find "$RUNNER_TEMP/server" -name llama-server -type f)
options=("${@:3}")
[ "${#options[@]}" -gt 0 ] || options=(-c 16384 -np 1 --jinja)
nohup "$server" -m "$RUNNER_TEMP/model.gguf" --host 127.0.0.1 --port 8080 "${options[@]}" \
  > "$RUNNER_TEMP/server.log" 2>&1 &
curl -fsS --retry 60 --retry-delay 5 --retry-all-errors -o /dev/null http://127.0.0.1:8080/health \
  || { tail -50 "$RUNNER_TEMP/server.log"; exit 1; }
