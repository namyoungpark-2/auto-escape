#!/bin/bash
# Mac(Apple Silicon) 빌드: ./build_mac.sh → dist/ZeroDive.app, dist/ZeroDive-mac-arm64.zip
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-/opt/homebrew/bin/python3.12}"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install -q pip==26.2.2
.venv/bin/python -m pip install -q -r requirements-build.txt
.venv/bin/python -m unittest test_zeroworld
.venv/bin/python -m PyInstaller --noconfirm --clean --windowed --name ZeroDive \
  --hidden-import selenium.webdriver.chrome.webdriver \
  --runtime-hook rthook_certs.py app.py
APP=dist/ZeroDive.app
SM="$APP/Contents/Frameworks/selenium/webdriver/common/macos/selenium-manager"
[ -x "$SM" ] || { echo "selenium-manager 없음 또는 실행 권한 없음: $SM" >&2; exit 1; }
LIST=$(.venv/bin/pyi-archive_viewer -l -r -b "$APP/Contents/MacOS/ZeroDive")   # pipefail+grep -q SIGPIPE 회피
grep -q 'selenium\.webdriver\.chrome\.webdriver' <<<"$LIST" || { echo "selenium.webdriver.chrome.webdriver 누락" >&2; exit 1; }
! grep -q zerodive_gui <<<"$LIST" || { echo "프로필 파일 포함됨" >&2; exit 1; }
codesign --verify --deep --strict "$APP"
rm -f dist/ZeroDive-mac-arm64.zip
ditto -c -k --keepParent "$APP" dist/ZeroDive-mac-arm64.zip   # zip -r은 .app 안 symlink를 깨뜨린다
echo "완료: $APP, dist/ZeroDive-mac-arm64.zip"
