"""방탈출 예약 통합 GUI — 키이스케이프·제로월드 다이브·둠이스케이프 탭. 실행: python app.py"""
import importlib
import pathlib
import sys
import tkinter as tk
from tkinter import scrolledtext, ttk

HERE = pathlib.Path(__file__).resolve().parent
# 브랜드 모듈(reserve, captcha, zeroworld_fire, doom_fire …)을 각 폴더에서 실행할 때처럼 찾게 한다(site-packages 보다 앞)
sys.path[1:1] = [str(HERE / d) for d in ("keyescape", "zero-dive", "doom-escape")]
# 세 GUI 모듈 이름이 모두 app 이라 폴더(이름공간 패키지)로 구분한다. exe 는 --hidden-import 로 담는다
BRANDS = [("키이스케이프", importlib.import_module("keyescape.app")),
          ("제로월드 다이브", importlib.import_module("zero-dive.app")),
          ("둠이스케이프", importlib.import_module("doom-escape.app"))]

import captcha     # noqa: E402  keyescape.app 이 쓰는 바로 그 모듈
import doom_fire   # noqa: E402


class Tab(ttk.Frame):
    """브랜드 App 에 root 대신 넘기는 탭. 창 관리 호출은 통합 창으로 돌린다."""
    app = close = None
    ok = False

    def title(self, *_):
        pass

    def protocol(self, _name, fn):
        self.close = fn

    def destroy(self):   # App.on_close 끝의 root.destroy() = "이 브랜드는 닫아도 된다"
        self.ok = True

    def deiconify(self):   # 키이스케이프 '곧 오픈' 알림: 그 탭으로 전환
        self.master.select(self)
        self.winfo_toplevel().deiconify()

    def lift(self, *_):
        self.winfo_toplevel().lift()

    def attributes(self, *a):
        return self.winfo_toplevel().attributes(*a)


HELP = [
    ("공통", """■ 화면 구성
• 창 위 탭(키이스케이프 / 제로월드 다이브 / 둠이스케이프)으로 브랜드를 고릅니다. 처음 고르는 탭은 그때 불러옵니다.
• 한 탭에서 대기를 걸어 둔 채 다른 탭으로 옮겨도 대기는 계속됩니다.
• 이 창의 위쪽 탭에서 브랜드별 이용방법과 주의 사항을 볼 수 있습니다.

■ 로그 보는 법
• 각 탭 아래 칸이 그 브랜드의 진행 기록입니다. 다른 탭을 보는 동안에도 계속 쌓이고, 돌아오면 이어서 보입니다.
• 파일로도 남습니다. 파일 탐색기 주소창에 %USERPROFILE% 을 입력하면 나오는 폴더(C:\\Users\\<사용자>)에 있습니다.
  - 키이스케이프: .keyescape_wait.log
  - 제로월드 다이브: .zerodive.log
  - 둠이스케이프: .doomescape.log
• 문제가 생기면 이 로그 파일을 보내 주세요. 예약번호가 들어 있으니 믿을 수 있는 사람에게만 보내세요.

■ 모든 브랜드 공통 주의
• 대기 중에는 프로그램을 끄지 말고, PC가 잠자기 모드에 들어가지 않게 하세요(노트북 덮개 닫기 금지).
• PC 시간대는 한국(KST)이어야 합니다.
• 예약 요청을 보내기 시작한 뒤에는 중단·취소할 수 없습니다.
• 결과 창만 믿지 말고 문자나 각 사이트의 예약 조회에서 꼭 다시 확인하세요.
• 실제 예약이 만들어집니다. 입금은 직접 하고, 안 갈 예약은 꼭 취소하세요.
• 창을 닫으면 진행 중인 브랜드마다 확인 창이 뜹니다. 한 탭에서 [예]를 누르면 그 대기는 바로 취소되고, 다른 탭에서 [아니오]를 눌러도 되살아나지 않습니다.
• 이름·휴대폰은 실제 예약자 정보로 적고, 여러 사람이 쓰는 PC에서는 'PC에 저장'을 체크하지 마세요.
"""),
    ("키이스케이프", """■ 준비물: Google Chrome

■ 바로 예약 (지금 비어 있는 시간)
1. 지점 → 테마 → 날짜 → 시간을 차례로 고릅니다.
2. 이름·휴대폰을 적고 인원을 고른 뒤 동의에 체크합니다.
3. [예약] → 확인 창에서 [예].
4. 크롬 창이 잠깐 뜹니다('로봇이 아닙니다' 확인용). 그대로 두세요.

■ 예약 대기 (오픈 시각에 자동 예약)
1. 지점 → 테마를 고르고, 날짜 목록 맨 아래 'OOOO-OO-OO (요일) · 10:00 오픈 대기' 항목을 고릅니다.
2. 시간·이름·휴대폰·인원·동의를 채우고 [예약 대기] → [예]. 버튼은 몇 시간 전에 미리 눌러도 됩니다.
3. '같은 요일 기록이 없습니다'가 뜨면 직접 입력 칸에 시각(예: 18:40)을 넣고 [적용], 금액도 직접 넣습니다.
   (프로그램을 켤 때마다 시간표를 기록하므로, 전날 한 번 켜 두면 다음부터는 기록이 생깁니다.)

■ 하면 안 되는 것
• 오픈 약 1분 40초 전에 크롬이 저절로 뜹니다. 이 크롬 창을 닫지 마세요.
• 그 크롬 창은 프로그램이 쓰는 창입니다. 다른 사이트를 보거나 다른 용도로 쓰지 마세요.
• 신호등·버스 같은 그림 고르기 문제가 나오면 직접 풀어 주세요. 안 풀면 예약 요청을 보내지 못합니다.
• 예약을 보내기 시작한 뒤에는 [대기 취소]가 되지 않습니다.

■ 그 밖에
• 그림 문제가 너무 자주 나오면: 뜬 크롬에서 Google 계정에 한 번 로그인해 두고, VPN은 끄세요.
• 프로그램을 여러 번 실행하면 창이 여러 개 뜹니다(최대 5개). 창마다 다른 대기를 걸 수 있습니다.
• 입금하지 않은 예약을 두면 온라인 예약이 막힐 수 있습니다('예약이 제한된 고객' 문구). 이때는 매장에 전화하세요.
"""),
    ("제로월드 다이브", """■ 준비물: Google Chrome (건대점만 지원)

■ 사용 순서
1. 테마를 고르고 날짜를 적은 뒤 [조회].
2. 시간과 인원을 고릅니다.
3. 오픈 시각을 확인합니다. 추정값(예약일 14일 전 12:30:00)이라 사이트 공지와 다르면 고치세요.
4. 이름·휴대폰을 적고, 오픈 몇 분 전에 [시작] → 확인 창 승인.
5. 크롬 창이 S1 → S2 → S3 순서로 하나씩 뜹니다. 창 위 색 띠의 번호와 같은 칸(S1 창 → S1 칸)에 그 창의 숫자를 입력하고 [입력].
6. 오픈 시각이 되면 자동으로 요청을 보냅니다. 성공하면 첫 번째로 성공한 크롬 창에 다음 단계 페이지가 열립니다. 거기서 안내를 확인하세요.

■ [시작] 후에는 끝날 때까지 아무것도 하지 마세요
• 로그 맨 아래에 '결과: …' 줄이 찍히고 결과 창이 뜰 때까지 크롬 창과 프로그램을 건드리지 마세요.
• 캡챠 숫자 입력(아래 '홈페이지가 안 열릴 때' 포함)만 예외입니다.

■ 크롬에 홈페이지가 안 열릴 때 (가끔 있음)
그 크롬 창에서 직접 아래처럼 하면 됩니다.
1. [홈으로] → [예약하기] 페이지로 갑니다.
2. 아무 테마의 빈자리(예약 가능한 시간)를 하나 누릅니다. 예약할 테마가 아니어도 상관없습니다.
3. 그 페이지에 보이는 자동등록방지 숫자를 프로그램의 같은 번호 칸(S1~S3)에 입력하고 [입력].
4. 그 페이지는 그대로 두세요. 이름 등을 입력하거나 제출하지 마세요. 예약은 프로그램이 처음 고른 테마로 보냅니다.

■ 하면 안 되는 것 (크롬 S1~S3 창)
• 새로고침(F5) 하지 마세요. 캡챠 숫자가 바뀌어 입력해 둔 숫자가 무효가 됩니다.
  (홈페이지가 아예 안 열린 경우만 위 '홈페이지가 안 열릴 때' 순서대로 이동하세요.)
• 캡챠 이미지를 누르지 마세요. 새 이미지로 바뀝니다. 숫자가 흐려서 바꾸고 싶으면 프로그램의 [새 이미지] 버튼을 쓰세요.
• 크롬 창을 닫지 마세요. 입력이 끝나 아래로 내려간(최소화된) 창도 그대로 두세요.
• 그 크롬 창의 예약 양식에 직접 입력하거나 제출하지 말고, 다른 페이지로 이동하지 마세요. 예약 요청은 프로그램이 보냅니다.
• 다른 창의 숫자를 넣지 마세요. 창 위 띠 색깔과 번호(S1 빨강, S2 파랑, S3 초록)를 확인하세요.

■ 주의
• 세션 3개로 최대 33회 요청을 보냅니다. 사이트가 차단할 수 있습니다.
• 두 세션이 동시에 성공해 예약이 2건 생길 수 있습니다. 예약 조회에서 확인하고, 중복이면 하나를 취소하세요.
• 발사가 시작된 뒤에는 취소할 수 없습니다.
"""),
    ("둠이스케이프", """■ 준비물: 없음 (크롬 불필요, 캡챠 없음)

■ 사용 순서
1. 지점(1호점 / 2호점 / DTH점(부평) / FEAR점(수원))을 고르고 날짜를 적은 뒤 [조회].
2. 테마·시각·인원을 고르고 이름·휴대폰을 적습니다.
   • 아직 안 열린 날짜는 7일 전 같은 요일 시간표를 후보로 보여 줍니다. 실제 시각이 다르면 직접 입력하세요.
3. 오픈 시각을 직접 입력합니다(YYYY-MM-DD HH:MM:SS). 오픈 시각은 확인되지 않았습니다(예약일 14일 전에 열리는 것으로 보임). 사이트 공지를 확인하세요.
4. [시작]. 오픈 1초 전부터 0.1초마다 조회하다가 슬롯이 보이면 예약 → 무통장입금 선택 → 확정까지 자동으로 진행합니다.

■ 먼저 드라이런으로 확인하세요
• [드라이런]을 체크하면 예약 제출 없이 조회까지만 합니다. 이미 열린 날짜로 테마·시각이 제대로 잡히는지 미리 확인하세요.
• 테마나 시각이 틀리면 30초 동안 '아직 없음'만 찍히다가 실패로 끝납니다.

■ 하면 안 되는 것
• 같은 테마·시각으로 창 두 개에서 동시에 대기를 걸지 마세요. 예약이 2건 생길 수 있습니다.
• 대기 중에 같은 시간을 브라우저로도 동시에 예약하지 마세요. 중복 예약이 될 수 있습니다.
• 예약 요청을 보내기 시작하면 [중단]이 꺼집니다. 그 뒤에는 끄지 말고 결과를 기다리세요.

■ 주의
• 오픈 후 30초 동안만 시도합니다. 이미 마감된 시간을 기다렸다 잡는 기능(취소 대기)은 없습니다.
• 인원 상한은 테마마다 다릅니다(예: 나폴리탄 2~5명).
• 예약금은 테마 가격의 절반이고, 입금은 직접 합니다. 취소는 사이트의 '예약확인/취소'에서 합니다.
• '확정까지 완료'가 떠도 사이트 '예약확인/취소'에서 꼭 확인하세요.
• 결제 단계에서 멈추면 결과에 결제 페이지 주소와 PHPSESSID 가 나오고, 홈 폴더에 doom_kcp_<번호>.html 이 저장됩니다. 사이트에서 예약 상태를 확인하세요.
• 로그에 '방화벽 차단'이 보이면 사이트가 요청을 막은 것입니다. 잠시 뒤 다시 시도하세요.
"""),
]


def show_help(root, page=0):
    """이용방법 창(공통·브랜드별 탭). 이미 열려 있으면 해당 탭을 앞으로 가져온다."""
    w = getattr(root, "help_win", None)
    if w is None or not w.winfo_exists():
        root.help_win = w = tk.Toplevel(root)
        w.title("이용방법")
        w.nb = ttk.Notebook(w)
        w.nb.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        w.texts = []
        for name, body in HELP:
            txt = scrolledtext.ScrolledText(w.nb, width=84, height=32, wrap="word")
            txt.insert("1.0", body)
            txt.configure(state="disabled")
            w.nb.add(txt, text=name)
            w.texts.append(txt)
        ttk.Button(w, text="닫기", command=w.destroy).pack(pady=8)
    w.nb.select(page)
    w.lift()
    return w


def build(root):
    bar = ttk.Frame(root)
    bar.pack(fill="x")
    # 보고 있는 브랜드 안내부터 연다
    ttk.Button(bar, text="이용방법", command=lambda: show_help(root, nb.index("current") + 1)).pack(
        side="right", padx=6, pady=(4, 0))
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)
    tabs = []
    for name, mod in BRANDS:
        t = Tab(nb)
        t.mod = mod
        nb.add(t, text=name)
        tabs.append(t)

    def show(_=None):
        t = nb.nametowidget(nb.select())
        if t.app is None:   # 처음 고를 때 만든다(제로월드·둠은 그 전에 네트워크 요청 없음)
            t.app = t.mod.App(t)
    nb.bind("<<NotebookTabChanged>>", show)
    show()   # 첫 탭(키이스케이프)은 바로: 켤 때 회차 수집 유지
    root.protocol("WM_DELETE_WINDOW", lambda: close_all(root, tabs))
    return nb, tabs


def close_all(root, tabs):
    """만든 탭마다 기존 닫기 확인을 거친다. 하나라도 '아니오'면 창을 둔다."""
    for t in tabs:
        if t.close:
            t.ok = False
            t.close()
            if not t.ok:
                return
    root.destroy()


if __name__ == "__main__":
    _inst, n = captcha.claim_instance()   # 소켓을 끝까지 쥐고 있어야 창 번호가 유지된다
    BRANDS[0][1].TAG = "[창%d] " % (n + 1) if n else ""
    doom_fire.SAVE_DIR = str(pathlib.Path.home())   # exe 기본값(임시 폴더)은 종료 때 지워진다
    r = tk.Tk()
    r.title("방탈출 예약" + (" (창 %d)" % (n + 1) if n else ""))
    build(r)
    r.mainloop()
