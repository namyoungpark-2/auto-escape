#!/bin/bash
# launchd 가 부름: run.sh <job이름> <launchd label>
# 실행 중 잠자기 방지, 끝나면 자기 launchd 등록을 지워 이듬해 다시 안 돌게 함
cd "$(dirname "$0")"
JOB="$1"; LABEL="$2"
/usr/bin/caffeinate -i /usr/bin/python3 -I booker.py "jobs/$JOB.json" >> "logs/$JOB.log" 2>&1
echo "exit=$?" >> "logs/$JOB.log"
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
