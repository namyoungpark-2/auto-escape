# captcha.py — reCAPTCHA v2 진단 + 토큰 발급
#   python captcha.py            # 화면에 창을 띄우고 자동 토큰 시도 + 진단
#   python captcha.py --noauto   # grecaptcha.execute() 없이 (체크박스 직접 클릭)
#   python captcha.py --keep     # 끝나도 크롬 유지

import os, sys, time, signal, subprocess, warnings, json, socket
warnings.filterwarnings("ignore", category=Warning, module="urllib3")

import requests
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import (NoAlertPresentException,
                                        WebDriverException)

BASE    = "https://www.keyescape.com"
SITEKEY = "6Le0ObMqAAAAAF7j701m2aQsHLQFe_KDYpKvw3jQ"
PORT    = 9223
PROFILE = os.path.expanduser("~/keyescape_tok")
BASE_PORT, BASE_PROFILE, CLAIM_PORT = PORT, PROFILE, 19223


def claim_instance(n=5):
    """창마다 크롬 포트·프로필을 따로 쓰도록 빈 번호(0~n-1)를 잡는다.
    돌려준 소켓을 앱이 끝날 때까지 쥐고 있어야 번호가 유지된다(종료되면 OS가 풀어 준다)."""
    global PORT, PROFILE
    for i in range(n):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", CLAIM_PORT + i))
        except OSError:
            s.close(); continue
        PORT, PROFILE = BASE_PORT + i, BASE_PROFILE + (str(i + 1) if i else "")
        return s, i
    return None, None   # 다 찼으면 기본 포트·프로필(겹치면 서로 크롬을 끈다)

# ── 페이지 스크립트보다 먼저 주입: 알림 무력화 + 기록 ──
KILL_JS = r"""
window.__alerts = [];
window.__navs = 0;
(function(){
  try {
    window.alert   = function(m){ try{ window.__alerts.push({m:String(m), s:(new Error()).stack}); }catch(e){} };
    window.confirm = function(){ return true; };
    window.prompt  = function(){ return ""; };
    window.print   = function(){};
  } catch(e) {}
})();
"""


def chrome_exe():
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if os.path.exists(p):
            return p
    raise RuntimeError("크롬 실행 파일을 못 찾음 — chrome_exe() 경로를 직접 수정하세요")


def cdp_alive(port=PORT, timeout=0.5):
    try:
        return requests.get(f"http://127.0.0.1:{port}/json/version", timeout=timeout).ok
    except Exception:
        return False


WIN = os.name == "nt"


def port_pids(port=PORT):
    """port를 LISTEN 중인 pid 목록."""
    if WIN:
        out = subprocess.run(["netstat", "-ano"], capture_output=True,
                             text=True, errors="ignore").stdout
        # LISTEN 소켓은 상대 주소가 *:0 — 상태 문자열(LISTENING)은 OS 언어마다 달라서 안 씀
        return sorted({int(c[4]) for c in (l.split() for l in out.splitlines())
                       if len(c) == 5 and c[0] == "TCP" and c[1].endswith(f":{port}")
                       and c[2].endswith(":0") and c[4] != "0"})
    r = subprocess.run(["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                       capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def kill_pid(pid, force=False):
    if WIN:
        # /T: 크롬 자식 프로세스까지 함께 종료
        subprocess.run(["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else []),
                       capture_output=True)
    else:
        try: os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        except ProcessLookupError: pass


def free_port(port=PORT):
    """포트를 잡고 있는 기존 크롬을 종료 — 멈춘 탭에 붙으면 무한 로딩되므로 항상 새로 띄운다."""
    pids = port_pids(port)
    if not pids:
        return
    print(f"[TokenBox] 포트 {port} 사용 중 (pid {pids}) → 종료", flush=True)
    for force in (False, True):
        for pid in pids:
            kill_pid(pid, force)
        for _ in range(25):
            if not port_pids(port):
                time.sleep(0.5)   # 프로필 잠금 해제 대기
                return
            time.sleep(0.2)
    raise RuntimeError(f"포트 {port}를 점유한 프로세스를 종료하지 못했습니다: {pids}")


class TokenBox:
    def __init__(self, port=None, profile=None, verbose=True):
        port, profile = port or PORT, profile or PROFILE   # claim_instance 이후 값을 읽는다
        self.port, self.verbose = port, verbose
        self._log(f"chrome: {chrome_exe()}")

        free_port(port)
        args = [chrome_exe(),
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile}",
                # 창이 가려져도 렌더/타이머 유지 (맥 필수)
                "--disable-backgrounding-occluded-windows",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                # ★ 화면 밖 음수 좌표 제거 (감지 후보 ② 배제)
                "--window-position=40,40",
                "--window-size=1180,760",
                "--no-first-run", "--no-default-browser-check",
                "--lang=ko-KR",
                "about:blank"]
        self._log("크롬 실행 중...")
        subprocess.Popen(args)
#         subprocess.Popen(args, stdout=subprocess.DEVNULL,
#                          stderr=subprocess.DEVNULL)
        for _ in range(75):
            if cdp_alive(port):
                break
            time.sleep(0.2)
        else:
            raise RuntimeError(
                f"CDP 포트({port})가 안 열렸습니다.\n")

        o = Options()
        o.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
        self.d = webdriver.Chrome(options=o)
        self.d.set_script_timeout(60)
        self.d.set_page_load_timeout(40)

        # ★ 모든 새 문서에 KILL_JS 주입 (사이트 스크립트보다 먼저 실행됨)
        self.d.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument",
                               {"source": KILL_JS})
        self._log("CDP 연결 + 알림 차단 주입 완료")
        self._render()

    def _log(self, m):
        if self.verbose:
            print(f"[TokenBox] {m}", flush=True)

    def _drain_alert(self):
        """혹시 남아있는 네이티브 알림을 즉시 닫는다."""
        try:
            a = self.d.switch_to.alert
            msg = a.text
            a.accept()
            self._log(f"네이티브 alert 차단: {msg!r}")
            return True
        except (NoAlertPresentException, WebDriverException):
            return False

    def _render(self):
        """위젯을 explicit 모드로 새로 렌더 (토큰은 1회용)"""
        self.d.get(f"{BASE}/reservation1.php")
        self._drain_alert()
        self.d.execute_script(f"""
          window.__rcReady = false;
          window.__rc = document.createElement('div');
          window.__rc.style.cssText = 'position:fixed;left:24px;bottom:24px;z-index:2147483647;'
            + 'background:#fff;padding:12px;border:3px solid #f60;border-radius:6px;';
          document.body.appendChild(window.__rc);
          window.__rcLoad = function() {{
            try {{
              window.__wid = grecaptcha.render(window.__rc, {{sitekey: '{SITEKEY}'}});
              window.__rcReady = true;
            }} catch (e) {{
              window.__rcErr = String(e);
            }}
          }};
          var s = document.createElement('script');
          s.src = 'https://www.google.com/recaptcha/api.js?onload=__rcLoad&render=explicit&hl=ko';
          document.head.appendChild(s);
        """)
        for _ in range(50):
            self._drain_alert()
            if self.d.execute_script("return !!window.__rcReady"):
                self._log("위젯 렌더 완료")
                return
            err = self.d.execute_script("return window.__rcErr || ''")
            if err:
                raise RuntimeError(f"grecaptcha.render 실패: {err}")
            time.sleep(0.4)
        raise RuntimeError("grecaptcha 로드 실패 — Google 스크립트 차단 여부 확인")

    CHECKBOX_SELECTORS = [
        "input[type='checkbox']",
        "#recaptcha-checkbox",
        ".rc-checkbox",
        "[role='checkbox']",
    ]

    def _find_checkbox(self):
        """현재 컨텍스트(메인 문서 또는 frame 안)에서 클릭 가능한 체크박스를 찾는다."""
        for sel in self.CHECKBOX_SELECTORS:
            try:
                els = self.d.find_elements(By.CSS_SELECTOR, sel)
                for el in els:
                    try:
                        if el.is_displayed() and el.is_enabled():
                            return el
                    except Exception:
                        continue
            except Exception:
                continue
        return None

    def _recaptcha_frames(self):
        """src에 'recaptcha'가 포함된 iframe들을 반환."""
        out = []
        try:
            iframes = self.d.find_elements(By.TAG_NAME, "iframe")
        except Exception:
            return out
        for f in iframes:
            try:
                src = f.get_attribute("src") or ""
            except Exception:
                continue
            if "recaptcha" in src.lower():
                out.append(f)
        return out

    def challenge_open(self):
        """그림 문제 창(src에 bframe이 든 iframe)이 화면에 떠 있으면 True."""
        for f in self._recaptcha_frames():
            try:
                if "bframe" in (f.get_attribute("src") or "") and f.is_displayed():
                    return True
            except Exception:
                continue
        return False

    def try_click_recaptcha(self):
        """메인 문서 또는 recaptcha iframe 안의 체크박스를 찾아 클릭한다. 성공 시 True.
        그림 문제가 떠 있으면 아무것도 누르지 않는다(다시 누르면 문제가 새로 시작되고, 연속 클릭은 봇 신호)."""
        if self.challenge_open():
            if not getattr(self, "_chal", False):
                self._log("그림 문제 표시 — 크롬 창에서 직접 풀어 주세요")
            self._chal = True
            return False
        self._chal = False
        # 1) 메인 문서의 체크박스
        cb = self._find_checkbox()
        if cb is not None:
            cb.click()
            self._log("메인 체크박스 자동 클릭")
            return True

        # 2) recaptcha iframe 안의 체크박스
        for f in self._recaptcha_frames():
            try:
                if "bframe" in (f.get_attribute("src") or ""):
                    continue   # 그림 문제 칸은 건드리지 않는다
                self.d.switch_to.frame(f)
                try:
                    cb = self._find_checkbox()
                    if cb is not None:
                        cb.click()
                        self._log("iframe 체크박스 자동 클릭")
                        return True
                finally:
                    self.d.switch_to.default_content()
            except Exception:
                continue
        return False

    def token(self, timeout=60, auto_execute=True):
        """파이썬 쪽 폴링. alert·리로드에 강함."""
        self._log(f"토큰 대기 (최대 {timeout}초, auto_execute={auto_execute})")
        end = time.time() + timeout
        tried = not auto_execute
        last_render = time.time()

        while time.time() < end:
            self._drain_alert()                       # ★ 매 루프마다
            self.try_click_recaptcha()
            try:
                ready = self.d.execute_script(
                    "return !!(window.__rcReady && window.__wid !== undefined)")
                if not ready:
                    if time.time() - last_render > 3:
                        self._log("위젯 사라짐(페이지 리로드 추정) → 재렌더")
                        self._render()
                        last_render = time.time()
                    time.sleep(0.4)
                    continue
                tok = self.d.execute_script(
                    "try{return grecaptcha.getResponse(window.__wid)||''}catch(e){return ''}")
                if tok:
                    self._log("토큰 확보")
                    return tok

                if not tried:
                    tried = True
                    self.d.execute_script(
                        "try{grecaptcha.execute(window.__wid).catch(function(){})}catch(e){}")
                    self._log("grecaptcha.execute() 호출")
            except WebDriverException as e:
                self._log(f"스크립트 예외({type(e).__name__}) → 재시도")
            time.sleep(0.4)
        return None

    def reset(self):
        """다음 토큰용으로 위젯을 비운다. 앞서 받은 토큰은 계속 유효하다(실측)."""
        self.d.execute_script("try{grecaptcha.reset(window.__wid)}catch(e){}")

    def report(self):
        """진단 정보 수집 — 알림 스택이 핵심"""
        try:
            info = self.d.execute_script(r"""
              const c = document.createElement('canvas').getContext('webgl');
              const e = c && c.getExtension('WEBGL_debug_renderer_info');
              return JSON.stringify({
                url: location.href,
                webdriver: navigator.webdriver,
                screen: [window.screenX, window.screenY, window.screen.availWidth, window.screen.availHeight],
                outer: [window.outerWidth, window.outerHeight],
                inner: [window.innerWidth, window.innerHeight],
                visibility: document.visibilityState,
                hasFocus: document.hasFocus(),
                plugins: navigator.plugins.length,
                languages: navigator.languages,
                gpu: (c && e) ? c.getParameter(e.UNMASKED_RENDERER_WEBGL) : 'n/a',
                cdc: Object.keys(document).filter(k => /cdc_|selenium/i.test(k)),
                alerts: window.__alerts || []
              }, null, 1);
            """)
            print("\n" + "=" * 60)
            print(" 진단 정보")
            print("=" * 60)
            print(info)
        except Exception as e:
            print(f"[report 실패] {e}")


if __name__ == "__main__":
    noauto = "--noauto" in sys.argv
    keep   = "--keep" in sys.argv

    print("=" * 60)
    print(" reCAPTCHA v2 진단 + 토큰 발급")
    print("=" * 60, flush=True)

    tb = TokenBox()
    try:
        tb.report()
        tok = tb.token(timeout=45, auto_execute=not noauto)
        tb.report()

        print("\n" + "=" * 60)
        if tok:
            print(" 결과: 【토큰 발급 성공】")
            print(f" 토큰: {tok}")
            print(" → 브라우저는 토큰 전용, 나머지는 HTTP로 처리 가능")
        else:
            print(" 결과: 【토큰 없음】")
            print(" 위 'alerts' 의 stack 을 확인하세요 (감지 스크립트 위치)")
            if not noauto:
                print(" 체크박스형이면 창에서 체크박스를 직접 클릭해 보세요:")
                print("   python captcha.py --noauto --keep")
        print("=" * 60)
    finally:
        if keep:
            print("\n크롬은 열어둡니다. 직접 닫으세요.", flush=True)
        else:
            try: tb.d.quit()
            except Exception: pass
