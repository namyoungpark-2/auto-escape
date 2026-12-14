# ZeroDive 개발 문서

사용법은 [README.md](README.md)에 있다. 여기는 빌드·테스트·구조 설명이다.

## 소스로 실행
Python 3.12, Tk, Google Chrome이 필요하다.

    cd zero-dive
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python app.py

## CLI (터미널에서 크롬 3개 + 숫자 입력)
    python zeroworld_fire.py <날짜> <시간> "<오픈 날짜 시각>"
    python zeroworld_fire.py 2026-12-22 18:50 "2026-12-08 10:00:00"
CLI는 소스 상단의 `THEME_NUM`, `PERSON`, `NAME`, `MOBILE` 기본값을 쓴다(이름·번호는 예시값).

## 프로그램이 만드는 파일
| 파일 | 내용 |
|---|---|
| `~/.zerodive.log` | 로그(밀리초 시각). 문제가 생기면 이 파일을 본다 |
| `~/.zerodive_gui.json` | 저장을 체크했을 때만 생기는 예약자 정보(평문) |
| `zeroworld_captcha_N.png` | CLI 전용. GUI는 캡챠 이미지를 저장하지 않는다 |

## Mac 빌드
    cd zero-dive
    ./build_mac.sh
결과물은 `dist/ZeroDive.app`, `dist/ZeroDive-mac-arm64.zip`. Homebrew `python@3.12`와 `python-tk@3.12`가 필요하다. 다른 Python은 `PYTHON=/경로/python3.12 ./build_mac.sh`.

## Windows exe
통합 exe `AutoEscape.exe`(아티팩트 `AutoEscape-windows`)에 들어간다. 받는 법은 [../keyescape/DEVELOP.md](../keyescape/DEVELOP.md).

## 테스트
    cd zero-dive
    python -m unittest -v test_zeroworld
네트워크 없이 동작한다(urlopen·크롬은 mock). 실제 크롬 3개를 띄우는 실기 확인은 자동화돼 있지 않다.

## 파일
| 파일 | 역할 |
|---|---|
| `app.py` | 화면(Tkinter), 입력 검증 `check_start`, 프로필 저장 |
| `zeroworld_fire.py` | 조회, 크롬 세션, 대기, 발사. 단독 실행하면 CLI |
| `test_zeroworld.py` | 테스트 |
| `rthook_certs.py`, `build_mac.sh`, `requirements*.txt` | 빌드 |
