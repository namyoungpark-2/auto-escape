# KeyEscape 개발 문서

사용법은 [README.md](README.md)에 있다. 여기는 빌드·테스트·구조 설명이다.

## 실행에 필요한 것
- Google Chrome
- 인터넷 연결(첫 실행 때 chromedriver를 자동으로 내려받는다. 사내망·프록시에서는 실패할 수 있다)
- 예약자 정보는 홈 폴더의 `.keyescape_gui.json`에만 저장된다. 저장소와 실행 파일에는 들어가지 않는다.
- Mac 빌드는 Apple Silicon 전용이고, 빌드한 Mac과 같은 macOS 버전 이상에서만 실행된다.

## 소스로 실행
Python 3.12와 Tk가 필요하다.

    cd keyescape
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python app.py

## 프로그램이 만드는 파일 (모두 홈 폴더)
| 파일 | 내용 |
|---|---|
| `~/.keyescape_wait.log` | 예약·예약 대기 로그. 문제가 생기면 이 파일을 본다 |
| `~/.keyescape_slots.json` | 시간표를 조회할 때마다 쌓이는 회차 번호 기록(예약 대기가 쓴다) |
| `~/.keyescape_gui.json` | 저장을 체크했을 때만 생기는 예약자 정보 |
| `~/keyescape_tok`, `~/keyescape_tok2` … | 토큰용 크롬 사용자 폴더(창마다 하나) |

## Mac 빌드
    cd keyescape
    ./build_mac.sh
결과물은 `keyescape/dist/KeyEscape.app`과 `keyescape/dist/KeyEscape-mac-arm64.zip`이다. Homebrew `python@3.12`와 `python-tk@3.12`가 필요하다. 다른 Python을 쓰려면 `PYTHON=/경로/python3.12 ./build_mac.sh`로 실행한다.

## Windows exe 만들기와 받기
GitHub에 올린 뒤(`git push`) 빌드를 실행하고 결과를 받는다.

    cd ~/escape
    gh workflow run build-windows.yml
    sleep 10
    RUN=$(gh run list --workflow build-windows.yml --limit 1 --json databaseId --jq '.[0].databaseId')
    gh run watch "$RUN" --exit-status
    gh run download "$RUN" --name KeyEscape-windows --dir keyescape/dist-win

웹에서는 저장소 → Actions → build-windows → Run workflow를 누른다. 끝나면 실행 페이지 아래 Artifacts에서 받는다.

## 처음 열 때 경고
- Mac(다른 기기로 옮긴 경우): 시스템 설정 → 개인정보 보호 및 보안 → "그래도 열기"를 누른다. 또는 `xattr -dr com.apple.quarantine KeyEscape.app`을 실행한다.
- Windows: "Windows의 PC 보호" 창에서 추가 정보 → 실행을 누른다. 백신이 오탐하면 예외로 등록한다.

## 테스트
    cd keyescape
    python -m unittest test_reserve test_reserve_wait

## 파일
| 파일 | 역할 |
|---|---|
| `app.py` | 화면(Tkinter). 실행: `python app.py` |
| `reserve.py` | 바로 예약 |
| `reserve_wait.py` | 오픈 시각 예약 대기(겹쳐 보내기) |
| `captcha.py` | reCAPTCHA 토큰용 크롬. 단독 실행하면 토큰 발급 진단 |
| `api.py` | 키이스케이프 지점·테마·시간표·금액 조회. 단독 실행하면 전체 시간표를 `keyescape.json`으로 저장 |
| `test_reserve.py`, `test_reserve_wait.py` | 테스트(네트워크 없이 동작) |
