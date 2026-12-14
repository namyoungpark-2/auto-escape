#!/bin/bash
# 전용 프로필의 Chrome for Testing 으로 네이버 예약 페이지를 띄운다. 로그인은 사람이 직접 한다.
# 프로필(.cft-profile)에 로그인이 남으므로 다음부터는 다시 로그인하지 않아도 된다.
DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-9335}"
URL="${1:-$(node -p "require('$DIR/request.json').page")}"
CFT="$(ls -d "$HOME"/Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/"Google Chrome for Testing.app"/Contents/MacOS/"Google Chrome for Testing" 2>/dev/null | sort -V | tail -1)"
[ -x "$CFT" ] || { echo "Chrome for Testing 을 찾지 못했습니다 (npx playwright install chromium)"; exit 1; }
nohup "$CFT" \
  --user-data-dir="$DIR/.cft-profile" \
  --remote-debugging-port="$PORT" \
  --no-first-run --no-default-browser-check \
  "$URL" >/dev/null 2>&1 &
disown
echo "브라우저를 띄웠습니다 (디버깅 포트 $PORT). 네이버 로그인 후 ./send.sh 를 실행하세요."
