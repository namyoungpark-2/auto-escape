#!/bin/bash
# send.mjs 는 내장 WebSocket 이 필요해서 Node 22 이상으로 돌린다.
DIR="$(cd "$(dirname "$0")" && pwd)"
NODE="$(ls -d "$HOME"/.nvm/versions/node/v2[2-9]*/bin/node 2>/dev/null | sort -V | tail -1)"
exec "${NODE:-node}" "$DIR/send.mjs" "$@"
