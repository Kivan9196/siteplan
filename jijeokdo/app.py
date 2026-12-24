# -*- coding: utf-8 -*-
"""지적도 및 대지 생성 — 한 창에서 처리하는 데스크탑 앱.

배치 파일 세 개를 차례로 누르지 않아도 되게 모았다. 창 하나에서
① 작업본 만들기 → ② CAD에서 경계 그리기 → ③ 도면 만들기 · ④ 대지 모델링까지 간다.

**계산은 하지 않는다.** 전부 `python -m jijeokdo ...` 을 그대로 부른다.
그래서 특이케이스가 나오면 CLI 쪽만 고치면 되고, 이 화면은 손대지 않아도 된다.
"""
import os
import re
import sys
import glob
import json
from pathlib import Path
import queue
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import __version__, home, config_dir, assets_dir
from . import actual_ui, preferences, scene_ui
from .workspace_ui import Shell, card, strip, button, fold, MUTED, ACCENT
from .site3d.extent import MAX_RADIUS
from .site3d.elements import ELEMENTS, GROUPS, KEYS, LABELS, MARK_KEYS, expand

APP = '지적도 및 대지 생성'
NO_SITE = 3       # __main__.NO_SITE 와 같다. 경계가 아직 없다는 종료 코드
TOPO_INCOMPLETE = 4
SCALE_AUTO = '자동'
SB_AUTO = '자동 · 토지이음'
SB_TYPES = {'일반 아파트':'아파트','연립주택':'연립주택','다세대주택':'다세대주택'}


def cfg_mtime():
    try:
        return os.path.getmtime(os.path.join(config_dir(), 'default.yaml'))
    except OSError:
        return 0


def road_show():
    try:
        import yaml
        with open(os.path.join(config_dir(), 'default.yaml'), encoding='utf-8') as f:
            return _num(yaml.safe_load(f)['scale']['road_show_m'])
    except Exception:
        return '5'


def scale_choices():
    """출력(A3) 축척 목록 = 설정의 기하 축척 사다리 x 2."""
    try:
        import yaml
        with open(os.path.join(config_dir(), 'default.yaml'), encoding='utf-8') as f:
            return [int(d) * 2 for d in yaml.safe_load(f)['scale']['ladder']]
    except Exception:
        return [500, 600, 1000, 1200, 2000, 2400, 4000, 5000, 6000]
SB_MANUAL = '직접 입력'
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def work_dir():
    return os.environ.get('JIJEOK_WORK') or os.path.join(home(), '작업')


def _num(v):
    """'3.0' 처럼 소수점이 붙어 되살아나지 않게 한다."""
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else str(f)
    except Exception:
        return str(v)


def default_setback():
    """A manual distance must come from the user, never a generic pair."""
    return '', ''


def memo_path():
    return os.path.join(work_dir(), '_기억.json')


def load_memo():
    """작업본별로 한 번 넣은 값을 기억한다. 같은 대지를 다시 돌릴 때 안 적어도 되게."""
    try:
        with open(memo_path(), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_memo(name, drop=(), **kw):
    m = load_memo()
    m.setdefault(name, {}).update({k: v for k, v in kw.items() if v not in (None, '')})
    for k in drop:                      # 비워서 저장하는 것과 달리 기억 자체를 지운다
        m[name].pop(k, None)
    try:
        os.makedirs(work_dir(), exist_ok=True)
        with open(memo_path(), 'w', encoding='utf-8') as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def elements_path():
    return os.path.join(work_dir(), '_대지요소.json')


def load_elements():
    """④ 대지요소 중 뺀 것. 작업본과 상관없이 마지막 선택을 기억한다."""
    try:
        with open(elements_path(), encoding='utf-8') as f:
            saved = json.load(f)
        off = expand(saved['off'])
        # Older settings grouped all the lines together. Begin with a clean
        # road surface and keep the user's other element choices intact.
        if not saved.get('markings_version'):
            off.update(MARK_KEYS)
        return [k for k in KEYS if k in off]
    except (OSError, ValueError, KeyError, TypeError):
        return [*MARK_KEYS, 'guards']


def save_elements(off):
    try:
        os.makedirs(work_dir(), exist_ok=True)
        with open(elements_path(), 'w', encoding='utf-8') as f:
            json.dump({'off': list(off), 'markings_version': 1}, f, ensure_ascii=False)
    except Exception:
        pass


ELEMENTS_PER_ROW = 3


def site_dir(name):
    """대지 하나가 쓰는 폴더. 작업본·변환본·출력이 모두 여기 들어간다."""
    return os.path.join(work_dir(), name)


def work_mtime(name):
    """작업본(DXF·DWG 중 최신)의 수정 시각. 경계를 고쳐 그리면 추천을 다시 낸다."""
    ts = [os.path.getmtime(p) for p in (os.path.join(site_dir(name), '작업본' + e)
                                        for e in ('.dxf', '.dwg')) if os.path.exists(p)]
    return max(ts) if ts else 0


def works():
    """작업본 목록. 최근에 손댄 것(작업본 수정 시각)이 먼저. __main__._works 와 같은 순서."""
    out = []
    for d in glob.glob(os.path.join(work_dir(), '*')):
        if not os.path.isdir(d):
            continue
        t = work_mtime(os.path.basename(d))
        if t:
            out.append((t, os.path.basename(d)))
    out.sort(reverse=True)
    return [n for _, n in out]


class Runner:
    """CLI 를 자식 프로세스로 돌리고 출력을 줄 단위로 넘긴다."""

    def __init__(self, on_line, on_done):
        self.on_line, self.on_done = on_line, on_done
        self.proc = None
        self.stopped = False
        self.q = queue.Queue()

    @property
    def busy(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, args):
        if self.busy:
            return False
        env = preferences.public_env()
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUTF8'] = '1'
        cmd = [sys.executable, '-u', '-m', 'jijeokdo']
        if set(args)&{'--aerial','--shot3d','--vworld-buildings','apply-vworld-buildings'}:
            cmd.append('--confirm-data-rights')
        cmd += args
        self.stopped = False
        self.proc = subprocess.Popen(
            cmd, cwd=HERE, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self._pump, daemon=True).start()
        return True

    def _pump(self):
        for raw in self.proc.stdout:
            self.q.put(raw.decode('utf-8', 'replace').rstrip('\r\n'))
        # stdout 이 닫혀도 프로세스가 정리된 것은 아니다. wait() 로 실제 종료 코드를 받는다.
        # 전에는 None 을 넣어 실패도 전부 '완료'로 찍혔다.
        self.q.put(self.proc.wait())

    def poll(self):
        """tk 주 스레드에서 주기적으로 부른다. 위젯은 여기서만 만진다."""
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, int):          # 끝났다는 신호 = 종료 코드
                    self.on_done(item)
                    return
                self.on_line(item)
        except queue.Empty:
            pass

    def stop(self):
        if self.busy:
            self.stopped = True
            self.proc.terminate()


def _model_folder(app):
    selected = filedialog.askopenfilename(parent=app,title='완료 결과의 model.json 선택',
                                          filetypes=[('지적도 및 대지 생성 모델 입력','model.json')])
    if not selected:
        return None
    model = Path(selected)
    if model.name.lower() != 'model.json':
        messagebox.showwarning(APP,'완료 폴더의 model.json을 선택하세요.',parent=app)
        return None
    return model.parent


OUTPUT_FORMATS = ('SKP + 3DM', '3DM만 (Rhino)', 'SKP만')


def default_output():
    from . import sketchup_versions
    try:
        return OUTPUT_FORMATS[0] if sketchup_versions.resolve() else OUTPUT_FORMATS[1]
    except ValueError:
        # A stale installation selection should remain visible in output settings.
        return OUTPUT_FORMATS[1]


def rhino_args(app):
    option = getattr(app, 'rhino', None)
    choice = option.get() if option is not None else None
    if choice == OUTPUT_FORMATS[1]:
        return ['--rhino-only']
    return ['--rhino'] if choice in (True, OUTPUT_FORMATS[0]) else []


def detail_args(app, only):
    from .site3d.cost_display import DETAIL_MODES
    choice = app.detail_mode.get() if hasattr(app, 'detail_mode') else DETAIL_MODES['balanced']
    requested = next((key for key,label in DETAIL_MODES.items() if label == choice), 'balanced')
    return ['--detail-mode', 'full' if only else requested]


def building_glb_args(app):
    direct = getattr(app, 'vworld_buildings', None)
    if direct is not None and direct.get():
        return ['--vworld-buildings']
    enabled = getattr(app, 'building_glb_enabled', None)
    path = getattr(app, 'building_glb_path', None)
    return ['--building-glb', path] if enabled is not None and enabled.get() and path else []


def _log_args(args):
    """Show the command structure without passing private option values to the log."""
    confidential = {'--address','--out','--worksdir','--pick','--work','--input','--folder',
                    '--output-root','--pnus','--parcel-center','--parcel-hash','--project',
                    '--model','--skp','--ortho','--city-assets','--building-glb','--outlines','--dir'}
    visible = []
    hiding = False
    for value in args:
        word = str(value)
        if word.startswith('--'):
            key = word.split('=',1)[0]
            hiding = key in confidential or key.startswith('--actual-')
            visible.append(key+' [숨김]' if hiding else word)
        elif not hiding:
            visible.append(word)
    return ' '.join(visible)

class App(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.grid(sticky='nsew')
        master.columnconfigure(0, weight=1)
        master.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.runner = Runner(self.log, self.done)
        self.out_dir = None
        self.job_pick = None      # 실행을 수락한 작업의 대상. 끝날 때까지 바꾸지 않는다.
        self._job_active = False  # 프로세스 종료 후에도 큐의 결과·완료 신호를 다 받을 때까지 유지
        self.new_pick = None      # 1단계로 만드는 작업본 이름. 끝나면 3단계에서 고른다
        self.pending = None       # (작업본, 반경) — 만들기·넓히기가 성공하면 기억한다
        self._build()
        self.refresh()
        self._startup = (self.after(300, self.offer_migrate),
                         self.after(800, self.auto_recommend))
        # CAD 에서 경계를 저장하고 이 창으로 돌아오면 작업본이 바뀐 것이므로 추천을 새로 낸다.
        root = self.winfo_toplevel()
        root.bind('<FocusIn>', lambda e: e.widget is root and self.auto_recommend(), add='+')
        self._poll_timer = self.after(120, self._tick)

    def destroy(self):
        for timer in (*self._startup, self._poll_timer):
            self.after_cancel(timer)
        super().destroy()

    # ---------------------------------------------------------------- 화면
    def _build(self):
        self.shell = Shell(self, __version__)
        start, boundary, drawing, model = self.shell.pages
        self._work_picker()
        self._start_page(start)
        self._boundary_page(boundary)
        self._drawing_page(drawing)
        self._model_page(model)
        self.shell.footer()
        self.shell.select(0)

    def _work_picker(self):
        ui = self.shell
        picker = card(ui.host, 0)
        ui.work = picker.master.master
        ui.work_body = picker
        picker.columnconfigure(0, weight=1)
        row = strip(picker, 0)
        ui.work_label = ttk.Label(row, style='Field.TLabel', width=13)
        ui.work_label.pack(side='left')
        self.pick_var = tk.StringVar(master=self)
        self.pick = ttk.Combobox(row, state='readonly', width=16, textvariable=self.pick_var)
        self.pick.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.pick.bind('<<ComboboxSelected>>', lambda e: (self.recall(), self.auto_recommend()))
        button(row, '새로고침', self.refresh)
        button(row, 'CAD 열기', self.open_work)
        button(row, '출력 폴더', self.open_pick_out)

    def _start_page(self, page):
        form = card(page, 0, '새 작업 시작', '주소를 입력하고 지도에서 필지를 고르거나 CAD에서 직접 경계를 그리세요.')
        form.columnconfigure(0, weight=1)
        ttk.Label(form, text='대지 주소', style='Field.TLabel').grid(row=0, column=0, sticky='w')
        self.addr = ttk.Entry(form, font=('맑은 고딕',-16))
        self.addr.grid(row=1, column=0, sticky='ew', pady=(6,3))
        ttk.Label(form, text='시·군·구와 동, 지번 또는 도로명 주소를 입력하세요', style='Help.TLabel').grid(row=2, column=0, sticky='w')
        inputs = strip(form, 3, 14)
        inputs.columnconfigure(0, weight=1)
        ttk.Label(inputs, text='작업 이름', style='Field.TLabel').grid(row=0,column=0, sticky='w')
        self.name = ttk.Entry(inputs)
        self.name.grid(row=1, column=0, sticky='ew',pady=(6,3))
        ttk.Label(inputs, text='비워 두면 주소를 사용합니다.',style='Help.TLabel').grid(row=2,column=0,sticky='w')
        ttk.Label(inputs,text='CAD 작업본 반경',style='Field.TLabel').grid(row=0,column=1,sticky='w',padx=(20,0))
        radius = ttk.Frame(inputs)
        radius.grid(row=1,column=1,sticky='ew',padx=(20,0),pady=(6,3))
        self.work_r = ttk.Entry(radius,width=12)
        self.work_r.insert(0, '600')
        self.work_r.pack(side='left')
        ttk.Label(radius,text='m').pack(side='left',padx=(6,0))
        ttk.Label(inputs,text='100 ~ 5,000 m',style='Help.TLabel').grid(row=2,column=1,sticky='w',padx=(20,0))
        self.auto_topo = tk.BooleanVar(value=True)
        self.b_auto_topo = ttk.Checkbutton(form, variable=self.auto_topo,
            text='수치지형도 자동 받기 · 자동 신청은 데이터 설정 → API · 로그인')
        self.b_auto_topo.grid(row=4,column=0,sticky='w',pady=(10,0))
        self.open_sites = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, variable=self.open_sites, text='CAD 작업본을 만들 때 토지이음과 브이월드 열기 · 지번 복사').grid(
            row=5,column=0,sticky='w',pady=(5,0))
        ttk.Separator(form).grid(row=6,column=0,sticky='ew',pady=14)
        actions = strip(form, 7)
        self.fast = button(actions, '필지 선택 → 지적도 + 3D', self.pick_lots, 'Action')
        self.b1 = button(actions, '작업본 만들고 CAD 열기', self.do_prepare)
        ttk.Label(actions,text='3D 반경은 지도에서 설정합니다.',style='Help.TLabel',
                  wraplength=214).pack(side='left',padx=(6,0))

        row = strip(self.shell.work_body, 1, 11)
        self.b_ext = button(row,'지금 작업본 넓히기',self.do_extend)
        self.b_topo = button(row,'수치지형도 받기',self.do_topo)
        button(row,'신청서 설정',self.ngii_form,'Quiet')
        self.ext_for = ttk.Label(self.shell.work_body,style='Help.TLabel',wraplength=635)
        self.ext_for.grid(row=2,column=0,sticky='w',pady=(7,0))
        self.shell.work_more = (row,self.ext_for)

    def _boundary_page(self, page):
        body = card(page, 0, 'CAD에서 경계 지정',
                    '직접 그리는 작업에만 필요합니다. 지도에서 필지를 선택했다면 이 단계는 건너뛰세요.')
        body.columnconfigure(0, weight=1)
        for i, (layer, description) in enumerate([
                ('site', '대지 경계를 닫힌 폴리라인으로 그립니다.'),
                ('남길도로', '경계 안에서 도로와 해치를 유지할 영역을 지정합니다.'),
                ('남길지적', '경계 안에서 지적선과 지번을 유지할 영역을 지정합니다.'),
                ('도로확폭', '확폭할 영역을 그립니다. 대지 면적은 유지하고 확폭 면적을 개요에 표시합니다.')]):
            r = strip(body, 2*i, 7)
            ttk.Label(r,text=layer,width=13,style='Accent.TLabel').pack(side='left',anchor='n')
            ttk.Label(r,text=description,wraplength=520,justify='left').pack(side='left')
            ttk.Separator(body).grid(row=2*i+1,column=0,sticky='ew',pady=(9,0))
        ttk.Label(body,text='각 레이어에 닫힌 선으로 그리고 원래 작업본에 저장하세요 (Ctrl+S).',
                  style='Field.TLabel').grid(row=8,column=0,sticky='w',pady=(14,6))
        ttk.Label(body,text='범위가 부족하면 CAD를 저장하고 닫은 뒤 01에서 반경을 바꾸고 ‘지금 작업본 넓히기’를 누르세요.',
                  style='Help.TLabel',wraplength=640).grid(row=9,column=0,sticky='w')
        actions=strip(body,10,16)
        button(actions,'토지이음·브이월드',self.do_sites)
        button(actions,'도면 설정으로 이동',lambda: self.shell.select(2),'Soft')
        button(actions,'대지 모델링으로 이동',lambda: self.shell.select(3),'Soft')

    def _drawing_page(self, page):
        f3 = card(page, 0, '도면 설정')
        f3.columnconfigure(1, weight=1)
        ttk.Label(f3,text='사업명',style='Field.TLabel',width=12).grid(row=1,column=0,sticky='w')
        self.project = ttk.Entry(f3)
        self.project.grid(row=1, column=1, sticky='ew', padx=6, pady=(6, 0))
        ttk.Label(f3, foreground='#777',
                  text='비워 두면 대지 주소를 사용합니다.', style='Help.TLabel'
                  ).grid(row=2, column=1, sticky='w', padx=6)

        ttk.Label(f3, text='대지 안의 공지',style='Field.TLabel').grid(row=3, column=0, sticky='w', pady=(6, 0))
        panel = ttk.Frame(f3)
        panel.grid(row=3, column=1, sticky='w', padx=6, pady=(6, 0))
        choices = ttk.Frame(panel)
        choices.pack(anchor='w')
        self.sb_pick = ttk.Combobox(choices, state='readonly', width=18)
        self.sb_pick.pack(side='left', padx=(0, 8))
        self.sb_pick.bind('<<ComboboxSelected>>', lambda e: self.show_sb())
        self.sb_use = ttk.Combobox(choices, state='readonly', width=11, values=tuple(SB_TYPES))
        self.sb_use.current(0)
        self.sb_use.pack(side='left', padx=(0,8))
        self.sb_use.bind('<<ComboboxSelected>>', lambda e:self.show_sb())
        self._sb_preview = None
        ttk.Button(choices, text='조례 목록·검색', command=self.ord_list).pack(side='left')
        sb = ttk.Frame(panel)
        sb.pack(anchor='w',pady=(5,2))
        ttk.Label(sb, text='건축선').pack(side='left')
        self.sb_road = ttk.Entry(sb, width=4)
        self.sb_road.pack(side='left', padx=(4, 2))
        ttk.Label(sb, text='m      인접대지경계선').pack(side='left')
        self.sb_other = ttk.Entry(sb, width=4)
        self.sb_other.pack(side='left', padx=(4, 2))
        ttk.Label(sb, text='m').pack(side='left')
        self.sb_from = ttk.Label(f3, text='', style='Help.TLabel', justify='left',wraplength=526)
        self.sb_from.grid(row=4, column=1, sticky='w', padx=6)

        # 축척: 자동(대지 + 접한 도로 25 m 가 들어가는 가장 큰 축척) 또는 사용자가 고정
        ttk.Label(f3, text='축척',style='Field.TLabel').grid(row=5, column=0, sticky='w', pady=(6, 0))
        sc = ttk.Frame(f3)
        sc.grid(row=5, column=1, sticky='w', padx=6, pady=(6, 0))
        self.scale_pick = ttk.Combobox(sc, state='readonly', width=12,
                                       values=[SCALE_AUTO] + [f'1/{d}' for d in scale_choices()])
        self.scale_pick.set(SCALE_AUTO)
        self.scale_pick.pack(side='left')
        self.scale_pick.bind('<<ComboboxSelected>>', lambda e: self.show_rec())
        self.scale_from = ttk.Label(sc, text='', style='Help.TLabel', wraplength=340)
        self.scale_from.pack(side='left', padx=8)

        # 주변 범위는 경계를 그린 뒤에야 정할 수 있다(축척이 경계에서 나온다). 그래서 3단계에 둔다.
        ttk.Label(f3, text='주변 범위',style='Field.TLabel').grid(row=6, column=0, sticky='w', pady=(6, 0))
        rd = ttk.Frame(f3)
        rd.grid(row=6, column=1, sticky='w', padx=6, pady=(6, 0))
        self.rad_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(rd, variable=self.rad_auto, command=self.toggle_rad,
                        text='추천대로').pack(side='left', padx=(0, 10))
        ttk.Label(rd, text='반경').pack(side='left')
        self.rad = ttk.Entry(rd, width=7)
        self.rad.pack(side='left', padx=(4, 2))
        ttk.Label(rd, text='m').pack(side='left')
        ttk.Button(rd, text='추천 계산', width=9, command=self.do_recommend).pack(side='left', padx=8)
        self.rad_from = ttk.Label(rd, text='', style='Help.TLabel', wraplength=205)
        self.rad_from.pack(side='left')

        # 도곽: 대지 경계가 여러 개 인식됐을 때만 보인다. 전체를 감싸는 큰 도곽 / 대지별 개별 도곽.
        self.sheet_lbl = ttk.Label(f3, text='도곽',style='Field.TLabel')
        self.sheet_row = ttk.Frame(f3)
        self.sheet_whole = tk.BooleanVar(value=True)
        self.sheet_each = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.sheet_row, variable=self.sheet_whole,
                        text='전체 도곽').pack(side='left', padx=(0, 10))
        ttk.Checkbutton(self.sheet_row, variable=self.sheet_each,
                        text='개별 도곽').pack(side='left', padx=(0, 10))
        ttk.Label(self.sheet_row, text='개별 축척').pack(side='left')
        self.each_pick = ttk.Combobox(self.sheet_row, state='readonly', width=9,
                                      values=[SCALE_AUTO] + [f'1/{d}' for d in scale_choices()])
        self.each_pick.set(SCALE_AUTO)
        self.each_pick.pack(side='left', padx=(4, 8))
        self.each_pick.bind('<<ComboboxSelected>>', lambda e: self.show_rec())
        self.sheet_from = ttk.Label(self.sheet_row, text='', style='Help.TLabel',wraplength=155)
        self.sheet_from.pack(side='left')

        # 결과 도면에 더 넣는 것. 1)원본+표고 2)지적도 도곽 은 늘 만든다.
        ttk.Label(f3, text='추가 자료',style='Field.TLabel').grid(row=8, column=0, sticky='w', pady=(6, 0))
        exr = ttk.Frame(f3)
        exr.grid(row=8, column=1, sticky='w', padx=6, pady=(6, 0))
        self.ex_compare = tk.BooleanVar(value=True)
        self.ex_aerial = tk.BooleanVar(value=True)
        self.ex_3d = tk.BooleanVar(value=True)
        self.ex_photo = tk.BooleanVar(value=True)
        self.ex_ole = tk.BooleanVar(value=True)
        self.view_mode = tk.StringVar(value='동서남북')
        def option(var,title,r,c,**kw):
            box = ttk.Checkbutton(exr,variable=var,text=title,**kw)
            box.grid(row=r,column=c,sticky='w',padx=(0,12),pady=3)
            return box
        option(self.ex_compare,'지적도 + 수치지형도 비교',0,0)
        option(self.ex_ole,'사진 OLE 내장 · 원본 없이 열기',0,1)
        photo = option(self.ex_photo,'항공사진 단독 추가',1,1)
        option(self.ex_aerial,'항공사진 + 지적도 중첩',1,0,
               command=lambda:photo.configure(state='normal' if self.ex_aerial.get() else 'disabled'))
        views = ttk.Combobox(exr,textvariable=self.view_mode,width=16,state='readonly',
                            values=('동서남북','대지 대각선','대지 정면'))
        views.grid(row=2,column=1,sticky='w')
        option(self.ex_3d,'브이월드 3D 조감 4방향',2,0,
               command=lambda:views.configure(state='readonly' if self.ex_3d.get() else 'disabled'))
        self.b_compare_auto = ttk.Checkbutton(exr,variable=self.auto_topo,
            text='비교도에 빠진 수치지형도 자동 받기 · 01 설정과 연동')
        self.b_compare_auto.grid(row=3,column=0,columnspan=2,sticky='w',pady=3)

        b = ttk.Frame(f3)
        b.grid(row=9, column=0,columnspan=2,sticky='w',pady=(16,0))
        self.b3 = ttk.Button(b, text='도면 만들기', style='Action.TButton',command=self.do_build)
        self.b3.pack(side='left')
        self.b_out = ttk.Button(b, text='결과 폴더', command=self.open_out, state='disabled')
        # 그림을 DWG 안에 넣기 — 도면을 만들 때 GstarCAD 가 열려 있어 건너뛰었으면 닫고 누른다
        self.b_embed = ttk.Button(b, text='외부 사진 내장 사본', command=self.do_embed, state='disabled')
        self.b_out.pack(side='left', padx=6)
        self.b_embed.pack(side='left', padx=(0, 6))
        ttk.Button(b, text='토지이음·브이월드', style='Quiet.TButton',command=self.do_sites).pack(side='left', padx=6)

    def _model_page(self, page):
        panel = card(page, 0, '대지 모델링')
        panel.columnconfigure(0, weight=1)
        top = strip(panel, 0)
        ttk.Label(top, text='생성 범위',style='Field.TLabel',width=11).pack(side='left')
        self.pad3d = tk.StringVar(value='80')
        self.radius3d = tk.StringVar(value='1500')
        self.shape3d = tk.StringVar(value='원형 반경(m)')
        mode = ttk.Combobox(top,textvariable=self.shape3d,width=13,state='readonly',
                            values=('사각 여유(m)','원형 반경(m)'))
        mode.pack(side='left',padx=(10,4))
        distance = ttk.Combobox(top,width=6)
        distance.pack(side='left')
        def switch_extent(*_):
            if self.shape3d.get() == '원형 반경(m)':
                distance.configure(textvariable=self.radius3d,state='normal',
                                   values=(100,200,300,500,750,1000,1250,1500,2000,2500,3000))
            else:
                distance.configure(textvariable=self.pad3d,state='readonly',values=(30,50,80,120,150))
        self.shape3d.trace_add('write',switch_extent)
        switch_extent()
        self.flat3d = tk.BooleanVar(value=False)
        ttk.Checkbutton(top,text='평지로 생성',variable=self.flat3d).pack(side='left',padx=8)
        self.regional = tk.BooleanVar(value=True)
        ttk.Checkbutton(top,text='표고 부족 시 광역 지형',variable=self.regional).pack(side='left')
        self.ramps3d = tk.BooleanVar(value=True)
        options = strip(panel, 1, 6)
        ttk.Checkbutton(options,text='보도·횡단보도 접속부 턱낮춤(추정)',variable=self.ramps3d).pack(side='left')
        ttk.Separator(panel).grid(row=2,column=0,sticky='ew',pady=(9,12))
        scene_ui.setup(self, work_dir)
        self.scene_choice = scene_ui.SceneChoice(panel, self)
        self.scene_choice.grid(row=3,column=0,sticky='ew',pady=(0,12))
        actions = strip(panel, 5, 14)
        self.b4 = button(actions, '대지 모델링', self.do_model, 'Action')
        self.b_replay_scene = button(actions,'기존 결과로 다시 만들기',self.do_replay_scene,'Soft')
        self.recent_model = button(actions,'최근 SKP 열기',lambda:self.do_model(True))
        button(actions,'모델 폴더',self.model_folder)
        self.scene_output = self.scene_input = None
        self.b_scene_output = button(actions,'사본 폴더',
                                     lambda:self._show(self.scene_output,'저장한 사본 폴더를 확인하세요.'),
                                     state='disabled')
        ttk.Label(panel, text='기존 결과는 model.json으로 사본을 만듭니다. 저장 후 직접 편집한 내용은 반영되지 않습니다.',
                  style='Help.TLabel', wraplength=630).grid(row=6,column=0,sticky='w',pady=(6,0))
        tools = strip(panel,7,9)
        self.b_rhino_panel = button(tools,'Rhino 계획고·보정',lambda:self.do_rhino_panel(),'Soft')
        button(tools,'계획고 비교 · 단면 · 갱신 · 경량화',self.do_study,'Soft')
        ttk.Label(tools,text='자료 신뢰도는 SketchUp 도시 조감 메뉴와 Rhino 보정 창에서 확인하세요.',style='Help.TLabel',wraplength=248).pack(side='left')
        self.extra_buildings = fold(page, 4, '주변 건물 상세', 'GLB 선택 · 브이월드 3D 미리보기 및 적용')
        self._detail_panel(panel, 4)

        actual_ui.panel(self,page,1)
        elements = card(page,2)
        elements.columnconfigure(0,weight=1)
        self._elements_panel(elements,0)
        correct = card(page,3)
        correct.columnconfigure(0,weight=1)
        self._auto_panel(correct,0)
        photos = fold(page,5,'이전 버전 영상 내장','새 모델은 위에서 영상 투영을 선택하고 기존 결과로 다시 만드세요.')
        photo_row = strip(photos,0)
        button(photo_row,'정사영상 폴더',self.photo_folder)
        button(photo_row,'국토원 신청',lambda:self.do_model(True,request=True))
        button(photo_row,'영상 내장',lambda:self.do_model(True,True))
        ttk.Label(photo_row,text='국토원 신청은 로그인이 필요합니다.',style='Help.TLabel').pack(side='left',padx=4)
        review = fold(page,6,'도로 검토와 진단','보정 파일 적용 · 도시 진단 · 전국 검증 보고서')
        r = strip(review,0)
        for label,mode in [('도로 검토 지도','map'),('항공사진 대조','view'),('보정 파일 적용','edit')]:
            button(r,label,lambda m=mode:self.road_review(m))
        self.b_diagnose = button(r,'도시 진단',self.do_diagnose)
        self.b_field_report = button(r,'전국 검증 보고서',lambda:self.do_field_report())

    def _elements_panel(self, panel, row):
        """④ 대지요소 체크박스. 늘 펴 두면 자리를 많이 차지하므로 접었다 편다(처음엔 접힘)."""
        off = set(load_elements())
        self.elem_vars = {k: tk.BooleanVar(value=k not in off) for k in KEYS}
        self.elem_open = False
        head = ttk.Frame(panel)
        head.grid(row=row, column=0, sticky='ew', pady=(5, 0))
        self.elem_btn = ttk.Button(head, style='Soft.TButton', command=self.toggle_elements)
        self.elem_btn.pack(side='left')
        self.elem_sum = ttk.Label(head, style='Help.TLabel',wraplength=457)
        self.elem_sum.pack(side='left', padx=8)
        body = self.elem_body = ttk.Frame(panel, padding=(4, 9, 0, 0))
        body.grid(row=row + 1, column=0, sticky='ew')
        r = 0
        for group in GROUPS:
            items = [(k, label) for k, label, g in ELEMENTS if g == group]
            ttk.Label(body, text=group, foreground='#555').grid(row=r, column=0, sticky='nw', padx=(0, 12))
            for i, (k, label) in enumerate(items):
                ttk.Checkbutton(body, text=label, variable=self.elem_vars[k], command=self.elements_changed
                                ).grid(row=r + i // ELEMENTS_PER_ROW, column=1 + i % ELEMENTS_PER_ROW,
                                       sticky='w', padx=(0, 14))
            if group == '노면표시':
                last = r + (len(items)-1) // ELEMENTS_PER_ROW
                self.mark_all = ttk.Button(body, text='노면 전체 선택',
                                           command=lambda: self.set_elements(True, MARK_KEYS))
                self.mark_none = ttk.Button(body, text='노면 전체 해제',
                                            command=lambda: self.set_elements(False, MARK_KEYS))
                self.mark_all.grid(row=last, column=2, sticky='w', padx=(0, 8), pady=2)
                self.mark_none.grid(row=last, column=3, sticky='w')
            r += -(-len(items) // ELEMENTS_PER_ROW)
            if group == '노면표시':
                ttk.Separator(body).grid(row=r, column=0, columnspan=ELEMENTS_PER_ROW+1,
                                         sticky='ew', pady=4)
                r += 1
        bar = ttk.Frame(body)
        bar.grid(row=r, column=1, columnspan=ELEMENTS_PER_ROW, sticky='w', pady=(4, 0))
        ttk.Button(bar, text='모두 넣기', command=lambda: self.set_elements(True)).pack(side='left')
        ttk.Button(bar, text='모두 빼기', command=lambda: self.set_elements(False)).pack(side='left', padx=6)
        ttk.Label(bar, foreground='#777',
                  text='지형·대지·건물은 항상 포함됩니다.',style='Help.TLabel').pack(side='left', padx=6)
        body.grid_remove()
        self.show_elements()

    def toggle_elements(self):
        self.elem_open = not self.elem_open
        if self.elem_open:
            self.elem_body.grid()
        else:
            self.elem_body.grid_remove()
        self.show_elements()
        if hasattr(self, 'fit_panel'):
            self.fit_panel(self.elem_open)

    def set_elements(self, value, keys=KEYS):
        for key in keys:
            self.elem_vars[key].set(value)
        self.elements_changed()

    def elements_off(self):
        return [k for k in KEYS if not self.elem_vars[k].get()]

    def elements_changed(self):
        save_elements(self.elements_off())
        self.show_elements()

    def show_elements(self):
        off = self.elements_off()
        self.elem_btn.configure(text='▼ 대지요소 접기' if self.elem_open else '▶ 대지요소 펴기')
        count = sum(k not in off for k in MARK_KEYS)
        self.mark_all.configure(state='disabled' if count == len(MARK_KEYS) else 'normal')
        self.mark_none.configure(state='disabled' if count == 0 else 'normal')
        text = '노면표시 없음' if count == 0 else f'노면표시 {count}/{len(MARK_KEYS)}개'
        other = [LABELS[k] for k in off if k not in MARK_KEYS]
        if other:
            text += '  ·  그 외 제외 ' + ', '.join(other[:3])
            if len(other) > 3:
                text += f' 외 {len(other)-3}개'
        else:
            text += '  ·  도로·주변 요소 모두 선택'
        self.elem_sum.configure(text=text)

    # ---------------------------------------------------------------- 동작
    def refresh(self):
        names = works()
        self.pick['values'] = names
        if names and not self.pick.get():
            self.pick.set(names[0])          # 가장 최근에 만든 것
        elif not names:
            self.pick.set('')
        self.refresh_ord()                   # 방금 등록한 조례도 바로 목록에 뜬다
        self.recall()

    def recall(self):
        """고른 작업본에 기억해 둔 값을 되살린다. 기억이 없으면 기본값으로 되돌린다.

        되돌리지 않으면 앞 대지의 공지가 그대로 남아 딴 대지에 잘못 들어간다.
        """
        m = load_memo().get(self.pick.get().strip(), {})
        # 공지·사업명·주변 범위는 작업본을 바꿀 때만 되살린다. 같은 작업본이면 적고 있던 값을
        # 둔다(추천 계산·사이트 열기·도면 만들기가 끝날 때도 여기로 온다 — 전에는 공지를
        # 적어 둔 채 [토지이음·브이월드]를 누르면 끝날 때 지워졌다).
        # 바꿀 때는 기억이 없어도 비운다. 앞 대지의 사업명이 딴 대지 도곽에 들어가던 버그.
        name = self.pick.get().strip()
        if hasattr(self, 'auto_rule_vars'):
            self.refresh_auto_rules(name)
        if name != getattr(self, '_rad_for', None):
            self._rad_for = name
            # 조례 선택: 기억한 것(자동 / 지자체 / 직접 입력). 없으면 자동.
            mode = m.get('sb_mode') or ('manual' if m.get('sb_manual') else 'auto')
            self.refresh_ord()
            self.sb_use.set(next((k for k,v in SB_TYPES.items() if v==m.get('sb_use')),'일반 아파트'))
            if mode == 'manual':
                self.sb_pick.set(SB_MANUAL)
                r, o = (m['setback'].split(',') + [''])[:2] if m.get('setback') else default_setback()
                self._set_sb(r, o, editable=True)
            elif mode.startswith('pick:') and mode[5:] in self._ord_keys:
                self.sb_pick.set(self._ord_label(mode[5:]))
            else:
                self.sb_pick.set(SB_AUTO)
            self.project.delete(0, 'end')
            if m.get('project'):
                self.project.insert(0, m['project'])
            self.scale_pick.set(f"1/{m['scale']}" if m.get('scale') else SCALE_AUTO)
            self.each_pick.set(f"1/{m['each']}" if m.get('each') else SCALE_AUTO)
            self.sheet_whole.set(m.get('sheets', 'all') in ('all', 'whole'))
            self.sheet_each.set(m.get('sheets', 'all') in ('all', 'each'))
            self.rad_auto.set(not m.get('radius'))
            self.rad.configure(state='normal')
            self.rad.delete(0, 'end')
            if m.get('radius'):
                self.rad.insert(0, _num(m['radius']))
        self.show_sb()
        # 1단계 [넓히기]가 어느 작업본에 걸리는지 보여 준다
        if name:
            now = f"지금 {_num(m['work_r'])} m" if m.get('work_r') else '처음 크기 기록 없음(보통 600 m)'
            self.ext_for.configure(text=f'대상: {name} · {now}')
        else:
            self.ext_for.configure(text='대상: 없음 — 먼저 작업본을 만든다')
        self.show_rec()

    def rec_of(self, name):
        """기억해 둔 추천값. 작업본을 그 뒤에 고쳤으면 없는 것으로 본다."""
        rec = load_memo().get(name, {}).get('rec') or {}
        # 설정(축척 규칙 등)을 바꿔도 다시 계산한다 — 여백 5→0 때 옛 1/600 이 남아 있었다
        if (name and rec and rec.get('version') == __version__ and abs(rec.get('mtime', 0) - work_mtime(name)) < 1
                and abs(rec.get('cfg', 0) - cfg_mtime()) < 1):
            return rec
        return None

    def sheet_mode(self):
        """대지가 여럿일 때 고른 도곽. 하나면 None(물을 것이 없다)."""
        rec = self.rec_of(self.pick.get().strip())
        if not rec or len(rec.get('sites') or []) < 2:
            return None
        w, e = self.sheet_whole.get(), self.sheet_each.get()
        return 'all' if (w and e) else 'whole' if w else 'each' if e else ''

    def show_sheets(self, rec):
        sites = (rec or {}).get('sites') or []
        if len(sites) >= 2:
            self.sheet_lbl.grid(row=7, column=0, sticky='w', pady=(6, 0))
            self.sheet_row.grid(row=7, column=1, sticky='w', padx=6, pady=(6, 0))
            auto = f"자동이면 1/{rec['each']} · " if rec.get('each') else ''
            names = ', '.join(sites)
            if len(names) > 34:                      # 길면 줄인다(줄이 창 밖으로 나간다)
                names = names[:32] + '…'
            self.sheet_from.configure(text=f"{auto}대지 {len(sites)}개: {names}")
        else:
            self.sheet_lbl.grid_remove()
            self.sheet_row.grid_remove()

    def show_rec(self):
        rec = self.rec_of(self.pick.get().strip())
        self.show_sheets(rec)
        fixed = self.scale_pick.get() not in ('', SCALE_AUTO)
        if fixed:
            self.scale_from.configure(text=(
                f"고정 · 자동이면 1/{rec['scale']}" if rec else '고정')
                + ' · 주변 범위 추천은 도면 만들 때 이 축척으로 다시 정한다')
        else:
            self.scale_from.configure(text=(
                f"→ 1/{rec['scale']} (대지와 접한 도로 포함)" if rec
                else '아직 계산 전 — 작업본을 고르면 계산한다(경계가 있어야 한다)'))
        tip = f"추천 {rec['m']:,} m · A3 1/{rec['scale']} 도곽" if rec else '추천 전 — 경계를 그린 뒤 계산'
        if self.rad_auto.get():
            self.rad.configure(state='normal')
            self.rad.delete(0, 'end')
            if rec:
                self.rad.insert(0, str(rec['m']))
            self.rad.configure(state='disabled')
            self.rad_from.configure(text=tip)
        else:
            self.rad.configure(state='normal')
            self.rad_from.configure(text='직접 넣은 값 · ' + tip)

    def toggle_rad(self):
        if not self.rad_auto.get() and not self.rad.get().strip():
            rec = self.rec_of(self.pick.get().strip())
            if rec:                      # 추천값에서 출발해 늘리면 된다
                self.rad.configure(state='normal')
                self.rad.insert(0, str(rec['m']))
        self.show_rec()

    def auto_recommend(self):
        """작업본을 고르면 추천을 한 번 계산한다. 이미 계산했거나 다른 작업이 돌면 넘어간다."""
        name = self.pick.get().strip()
        if not name or self.runner.busy or self._job_active or self.rec_of(name):
            return
        if 'map' not in getattr(self.winfo_toplevel(),'_network_choices',()):
            return
        key = (name, work_mtime(name))
        tried = self.__dict__.setdefault('_rec_tried', set())
        if key in tried:                 # 경계가 없어 실패한 것을 되풀이하지 않는다
            return
        tried.add(key)
        self.do_recommend()

    def do_sites(self):
        """고른 작업본의 주소 필지로 토지이음·브이월드를 다시 연다(조례 확인용)."""
        name = self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '작업본을 고르십시오.')
            return
        self.run(['sites', '--worksdir', work_dir(), '--pick', name], '사이트 여는 중…', job_pick=name)

    def do_topo(self):
        """작업본 범위의 수치지형도를 국토정보플랫폼에 신청·받는다. 로그인은 도구 전용 크롬 창에서."""
        name = self.new_pick or self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '먼저 [① 작업본 만들기]를 하십시오. 작업본 범위만큼 받습니다.')
            return
        self.run(['topo', '--worksdir', work_dir(), '--pick', name], '수치지형도 신청·받는 중…')

    def data_settings(self,tab=0):
        if self._can_run():
            from .settings_ui import Settings
            Settings(self,tab)

    def ngii_form(self):
        self.data_settings(1)

    def profile_changed(self,before):
        self.winfo_toplevel()._network_choices=set()
        if before['actual']!=preferences.current()['actual']:
            self.reload_actual()
        if before['work']!=preferences.current()['work']:
            if hasattr(self, 'scene_mode'):
                scene_ui.set_images(self)
                scene_ui.city_ui.reset(self)
                self.scene_mode.set(scene_ui.load_mode(work_dir()))
                self.scene_input = self.scene_output = None
                self.b_scene_output.configure(state='disabled')
            self.out_dir=self.job_pick=self.new_pick=self.pending=self._rad_for=None
            self.pick.set('')
            for entry in (self.addr,self.name):
                entry.delete(0,'end')
            self.refresh()
        if before.get('sketchup')!=preferences.current().get('sketchup') and hasattr(self,'rhino'):
            if self.rhino.get()==OUTPUT_FORMATS[0] and default_output()==OUTPUT_FORMATS[1]:
                self.rhino.set(OUTPUT_FORMATS[1])
        self.log('데이터 설정을 적용했습니다.')

    def _work_radius(self):
        """1단계 '작업본 범위' 칸. 잘못 적었으면 알리고 None."""
        try:
            r = float(self.work_r.get())
            if not 100 <= r <= 5000:
                raise ValueError
            return r
        except ValueError:
            messagebox.showwarning(APP, '작업본 범위는 100 ~ 5000 m 사이 숫자로 적으십시오. 예: 1000')
            return None

    def do_extend(self, name=None, confirmed=False):
        """작업본 범위를 넓힌다. 2단계에서 그리다가 범위가 모자랄 때 1단계로 돌아와 누른다.

        대상은 3단계에서 골라진 작업본이다(1단계를 마치면 방금 만든 것이 골라진다).
        """
        if not self._can_run():
            return
        name = name or self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '넓힐 작업본이 없습니다. 먼저 [① 작업본 만들기]를 하십시오.')
            return
        r = self._work_radius()
        if r is None:
            return
        cur = load_memo().get(name, {}).get('work_r')
        if cur and r < cur:
            messagebox.showwarning(APP, f"'{name}' 은 지금 반경 {_num(cur)} m 입니다.\n"
                                        '작업본 범위 칸에 그와 같거나 큰 값을 적으십시오.\n'
                                        '(같은 값이면 그린 경계는 두고 자료만 다시 받습니다)')
            return
        if not confirmed and not messagebox.askokcancel(
                APP, f"'{name}' 작업본을 반경 {_num(r)} m 로 넓힙니다.\n\n"
                     '먼저 CAD 에서 작업본을 저장하고 닫으십시오. 열어 둔 채 나중에 저장하면\n'
                     '넓힌 작업본을 옛 것으로 덮어씁니다.\n\n'
                     '그린 경계는 그대로 옮기고, 원래 파일은 작업본_넓히기전_<시각> 으로 남깁니다.'):
            return
        if self.run(['extend', '--worksdir', work_dir(), '--pick', name, '--radius', _num(r),
                  '--open-cad'], '작업본 넓히는 중…', job_pick=name):
            self.pending = (name, r)

    def do_recommend(self):
        name = self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '작업본을 고르십시오.')
            return
        self.run(['recommend', '--worksdir', work_dir(), '--pick', name], '추천 범위 계산 중…', job_pick=name)

    def log(self, line, tag=None):
        if line.startswith('공지 확인 필요 · '):
            self._sb_warning = True
            self.shell.toggle_log(True)
        if line.startswith(('공지 적용 · ','공지 확인 필요 · ')) and getattr(self,'_sb_job',None):
            match = re.fullmatch(r'공지 적용 · ([0-9.]+)/([0-9.]+) m · (.+)', line)
            result = match.groups() if match else ('','',line)
            self._sb_preview = (self._sb_job,result)
            self.show_sb()
        if line.startswith('사진 OLE 내장'):
            self._ole_saved = True
        if line.startswith('사진 확인 필요'):
            self._image_warning=True
            self.shell.toggle_log(True)
        if line.startswith('비교도 생략'):
            self._compare_warning = True
            self.shell.toggle_log(True)
        if line.startswith('수치지형도 · '):
            step = line.split(' · ',1)[1]
            self.status.configure(text=step.split(' — ',1)[0])
            if step.startswith('미완료'):
                self._topo_warning = True
            if step.startswith(('로그인','신청서','미완료')):
                self.shell.toggle_log(True)
        self.text.configure(state='normal')
        self.text.insert('end', preferences.safe_message(line) + '\n', tag or ())
        self.text.see('end')
        self.text.configure(state='disabled')
        if getattr(self,'scene_input',None) and line.startswith('대지 표현 사본 저장 위치 '):
            candidate = Path(line.removeprefix('대지 표현 사본 저장 위치 ').strip())
            if (candidate.parent == self.scene_input.parent and candidate != self.scene_input
                    and candidate.is_dir() and (candidate/'model.json').is_file()):
                self.scene_output = str(candidate)
                self.b_scene_output.configure(state='normal')
        m = re.search(r'DWG 저장: (.+)$', line) or re.search(r'DXF 저장: (.+)$', line)
        if m:
            self.out_dir = os.path.dirname(m.group(1).strip())
            self.b_out.configure(state='normal')
            self.b_embed.configure(state='disabled' if getattr(self,'_ole_saved',False) else 'normal')
        # 주소를 기억해 둔다 — 3단계 '자동' 조례 찾기에 쓴다. 작업 이름이 지번뿐이어도 된다.
        # prepare 의 '주소 확인: …  →' 와 build 의 '대표필지 … ·' (문구를 바꾸면 여기도)
        m = re.search(r'주소 확인: (.+?)\s+→', line)
        if m and self.new_pick:
            save_memo(self.new_pick, addr=m.group(1).strip())
        m = re.search(r'대표필지 (.+?) ·', line)
        if m and self.job_pick:
            save_memo(self.job_pick, addr=m.group(1).strip())
            if self.job_pick == self.pick.get().strip():
                self.show_sb()
        # __main__._plan_frames 가 찍는 줄(대지가 여럿일 때만). 문구를 바꾸면 여기도 바꾼다.
        m = re.search(r'^대지 경계 (\d+)개: (.+)$', line)
        if m:
            self._job_sites = [x.strip() for x in m.group(2).split(',')]
        m = re.search(r'^개별 도곽 축척: 1/(\d+)', line)        # _plan_frames 가 찍는다
        if m:
            self._job_each = int(m.group(1))
        # __main__._choose · _plan_frames 가 찍는 줄. 문구를 바꾸면 여기도 바꾼다.
        m = re.search(r'추천 주변 범위: ([\d,]+) m \(A3 1/(\d+)', line)
        if m and self.job_pick:
            save_memo(self.job_pick, rec={'m': int(m.group(1).replace(',', '')),
                                          'scale': int(m.group(2)),
                                          'mtime': work_mtime(self.job_pick),
                                          'version': __version__, 'cfg': cfg_mtime(),
                                          'sites': list(getattr(self, '_job_sites', [])),
                                          'each': getattr(self, '_job_each', None)})
            if self.job_pick == self.pick.get().strip():
                self.show_rec()

    def busy(self, on, what=''):
        controls = [self.b1, self.b_ext, self.b3, self.b4, self.b_topo, self.b_diagnose]
        if hasattr(self, 'b_actual'):
            controls.append(self.b_actual)
        if hasattr(self, 'b_rollback'):
            controls.append(self.b_rollback)
        if hasattr(self, 'b_detail_cost'):
            controls.append(self.b_detail_cost)
        if hasattr(self, 'b_rhino'):
            controls.append(self.b_rhino)
        if hasattr(self, 'b_rhino_panel'):
            controls.append(self.b_rhino_panel)
        if hasattr(self, 'b_replay_scene'):
            controls.append(self.b_replay_scene)
        if hasattr(self, 'b_field_report'):
            controls.append(self.b_field_report)
        for w in controls:
            w.configure(state='disabled' if on else 'normal')
        self.status.configure(text=(what or '작업 중…') if on else '준비됨')
        if hasattr(self,'shell'):
            if '--rhino-only' in rhino_args(self):
                self.b_detail_cost.configure(state='disabled')
            self.fast.configure(state='disabled' if on else 'normal')
            self.b_auto_topo.configure(state='disabled' if on else 'normal')
            self.b_compare_auto.configure(state='disabled' if on else 'normal')
            self.shell.working(on)

    def _can_run(self):
        if self.runner.busy or self._job_active:
            messagebox.showinfo(APP, '아직 앞 작업이 돌고 있습니다.')
            return False
        return True

    def run(self, args, what, job_pick=None):
        if not self._can_run():
            return False
        from .disclosure import authorize
        auto = getattr(self, 'auto_topo', None)
        if auto is not None and auto.get() and (args[0] in ('prepare','extend')
                or (args[0]=='build' and '--compare-topo' in args and '--topo' not in args)
                or (args[0]=='model' and '--parcel-center' in args and '--flat' not in args)):
            args = [*args, '--auto-topo']
        if not authorize(self,args):
            return False
        self._sb_warning = False
        self._sb_job = None
        if args[0]=='build' and '--setback-use' in args:
            self._sb_job = (job_pick,work_mtime(job_pick or ""),self.sb_use.get())
            self._sb_preview = None
            self.show_sb()
        self._topo_warning = False
        self._compare_warning = False
        self._image_warning = False
        self._ole_saved = False
        self.job_pick = job_pick
        self._job_active = True
        self._job_sites = []
        self._job_each = None
        self.log('', None)
        self.log('$ ' + _log_args(args), 'good')
        self.busy(True, what)
        try:
            started = self.runner.start(args)
        except Exception:
            self._job_active = False
            self.job_pick = None
            self.busy(False)
            raise
        if not started:
            self._job_active = False
            self.job_pick = None
            self.busy(False)
        return started

    def done(self, code):
        self.scene_input = None
        self.busy(False)
        if hasattr(self, 'shell'):
            if code not in (0,NO_SITE) and not self.runner.stopped:
                self.shell.toggle_log(True)
            self.status.configure(text=('중지됨' if self.runner.stopped else '경계 지정 필요' if code==NO_SITE else
                                       '진행 기록 확인' if code else '작업 완료'))
        if self.runner.stopped:
            self.log('중지했습니다', 'bad')
        elif code == NO_SITE:                # 실패가 아니라 아직 2단계 전
            self.log('경계를 그리기 전입니다 — 2단계에서 그리고 저장하면 추천이 나옵니다')
        elif code == TOPO_INCOMPLETE:
            self.log('수치지형도 수신 상태를 위에서 확인하세요.', 'bad')
        else:
            self.log(('완료' if code == 0 else f'실패 (종료 코드 {code}) — 위 메시지를 보십시오'),
                     'good' if code == 0 else 'bad')
        if code == 0 and not self.runner.stopped and getattr(self,'_topo_warning',False):
            self.status.configure(text='수치지형도 확인 필요')
            self.log('작업본 보존 · 위 기록을 확인하세요. 로그인 대기가 끝났다면 로그인 후 03 비교도를 만들거나 01 수치지형도 받기를 누르세요.', 'bad')
        # 1단계로 새로 만든 작업본을 3단계에서 바로 고른다. 안 그러면 앞 대지가
        # 골라진 채로 남아 [도면 만들기]가 엉뚱한 대지를 만든다.
        if code == 0 and not self.runner.stopped and getattr(self,'_compare_warning',False):
            self.status.configure(text='도면 저장 · 비교도 생략')
            if getattr(self,'_topo_warning',False):
                self.log('비교도 생략 · 위 수신 기록을 확인하세요. 이미 접수한 건은 신청내역에서 확인하세요.', 'bad')
            else:
                self.log('비교도 생략 · 수치지형도 DXF와 범위, 01 자동 받기 설정을 확인하세요.', 'bad')
        if code == 0 and not self.runner.stopped and getattr(self,'_image_warning',False):
            self.status.configure(text='도면 저장 · 사진 확인 필요')
            self.log('사진 수신·내장 결과를 위 기록에서 확인하세요.', 'bad')
        if code==0 and not self.runner.stopped and getattr(self,'_sb_warning',False):
            if not (self._compare_warning or self._image_warning or self._topo_warning):
                self.status.configure(text='도면 저장 · 공지선 확인 필요')
            self.log('공지선 생략 · 토지이음 기준과 주택 유형을 확인하고 필요하면 직접 입력하세요.','bad')
        saved = self.new_pick and os.path.isfile(os.path.join(site_dir(self.new_pick),'작업본.dxf'))
        if (code == 0 or saved) and self.new_pick:
            self.pick.set(self.new_pick)
        if (code == 0 or saved) and self.pending:       # 작업본을 몇 m 로 만들었는지 기억한다(넓히기 판단용)
            save_memo(self.pending[0], work_r=self.pending[1])
        self.new_pick = self.pending = None
        self.job_pick = None
        self._job_active = False
        self.refresh()
        cb, self._after_reg = getattr(self, '_after_reg', None), None
        if cb and code == 0:                 # 조례 목록 창이 열려 있으면 그 목록도 새로
            try:
                cb()
            except tk.TclError:              # 창을 이미 닫았다
                pass

    def _tick(self):
        self.runner.poll()
        self._poll_timer = self.after(120, self._tick)

    def pick_lots(self):
        if not self._can_run():
            return
        if not self.addr.get().strip():
            messagebox.showwarning(APP,'1단계에 대지 주소를 먼저 입력하세요.')
            return
        from .disclosure import permit
        if not permit(self,'map'):
            return
        from .parcel_ui import Picker
        Picker(self,work_dir())

    def do_prepare(self):
        if not self._can_run():
            return
        addr = self.addr.get().strip()
        if not addr:
            messagebox.showwarning(APP, '대지 주소를 적으십시오.')
            return
        # 비우면 대지 주소를 그대로 쓴다(화면 설명·구현 규칙 그대로). 파일 이름에 못 쓰는 글자만 뺀다.
        # 전에는 마지막 낱말(지번)만 써서 설명과 달랐다.
        name = re.sub(r'[\\/:*?"<>|]', '', self.name.get().strip() or addr).strip(' .')
        if not name:
            messagebox.showwarning(APP, '작업 이름으로 쓸 수 있는 글자가 없습니다.')
            return
        r = self._work_radius()
        if r is None:
            return
        os.makedirs(work_dir(), exist_ok=True)
        out = os.path.join(site_dir(name), '작업본.dxf')
        if any(os.path.exists(out[:-4] + e) for e in ('.dxf', '.dwg')):
            # 범위가 모자라 1단계로 돌아온 경우가 대부분이다. 경계를 살리는 쪽을 먼저 권한다.
            ans = messagebox.askyesnocancel(
                APP, f"'{name}' 작업본이 이미 있습니다.\n\n"
                     f'[예]      그린 경계는 두고 반경 {_num(r)} m 로 다시 받는다 (넓히기·새 규칙 반영)\n'
                     '[아니오]  처음부터 새로 만든다 (그린 경계가 사라진다)\n'
                     '[취소]    그만둔다\n\n'
                     '어느 쪽이든 CAD 에서 작업본을 저장하고 닫은 뒤 진행하십시오.')
            if ans is None:
                return
            if ans:
                self.pick.set(name)
                self.do_extend(name, confirmed=True)
                return
        started = self.run(['prepare', '--address', addr, '--out', out, '--radius', _num(r), '--open-cad']
                 + (['--source','shp'] if preferences.current()['local_shp'] else [])
                 + (['--open'] if self.open_sites.get() else []), '자료를 받는 중…')
        if started:
            self.new_pick = name
            self.pending = (name, r)
            save_memo(name, addr=addr)

    def model_folder(self):
        name = self.pick.get().strip()
        if name and name in works():
            self._show(os.path.join(work_dir(),name,'대지모델링'), '먼저 ④ 대지 모델링을 실행하세요.')

    def _auto_panel(self, parent, row):
        from .site3d.auto_rules import RULES

        panel = ttk.Frame(parent)
        panel.grid(row=row, column=0, sticky='ew', pady=(4, 0))
        panel.columnconfigure(0, weight=1)
        action = ttk.Frame(panel)
        action.grid(row=0, column=0, sticky='w')
        self.auto_rule_caption = tk.StringVar(value='관찰 모드 · 제안만')
        ttk.Label(action, textvariable=self.auto_rule_caption,style='Help.TLabel').grid(row=0, column=1,padx=8, sticky='w')
        self.b_auto_rules = ttk.Button(action, text='자동 보정 설정', style='Soft.TButton',command=self.toggle_auto_rules)
        self.b_auto_rules.grid(row=0, column=0)
        self.b_rollback = ttk.Button(action, text='직전 자동 보정 원복', command=self.do_auto_rollback)
        self.b_rollback.grid(row=0, column=2)

        self.auto_rule_body = ttk.Frame(panel)
        self.auto_rule_body.grid(row=1, column=0, sticky='w', padx=(5, 0), pady=(4, 0))
        ttk.Label(self.auto_rule_body, text='이번 ④ 생성에만 적용할 보정을 선택하세요.',
                  wraplength=592, justify='left').grid(row=0, column=0, sticky='w')
        self.auto_rule_vars = {}
        self.auto_rule_widgets = {}
        for index, (key, label) in enumerate(RULES.items(), 1):
            var = tk.BooleanVar(value=False)
            self.auto_rule_vars[key] = var
            check = ttk.Checkbutton(self.auto_rule_body, text=label, variable=var, command=self.show_auto_rules)
            check.grid(row=index, column=0, sticky='w')
            self.auto_rule_widgets[key] = check
        self.auto_rule_note = ttk.Label(self.auto_rule_body, style='Help.TLabel', wraplength=592, justify='left')
        self.auto_rule_note.grid(row=len(RULES) + 1, column=0, sticky='w')
        self.auto_rule_warning = ttk.Label(self.auto_rule_body, wraplength=592, justify='left')
        self.auto_rule_warning.grid(row=len(RULES) + 2, column=0, sticky='w')
        self.auto_rule_body.grid_remove()
        self.refresh_auto_rules(self.pick.get().strip())
        if hasattr(self, 'pick_var'):
            self.pick_var.trace_add('write', lambda *_: self.refresh_auto_rules(self.pick_var.get().strip()))

    def toggle_auto_rules(self):
        if self.auto_rule_body.grid_info():
            self.auto_rule_body.grid_remove()
        else:
            self.refresh_auto_rules(self.pick.get().strip())
            self.auto_rule_body.grid()
        if hasattr(self, 'fit_panel'):
            self.fit_panel(bool(self.auto_rule_body.grid_info()))

    def refresh_auto_rules(self, name):
        only = '--rhino-only' in rhino_args(self)
        self.auto_rule_note.configure(text='수동 보정·잠금 주변과 횡단보도는 그대로 유지합니다.' if only else
                                      '횡단보도 위치 변경은 도시 진단에서 제안으로 확인합니다.')
        location = Path(site_dir(name)).absolute() if name else None
        if location != getattr(self, '_auto_rules_project', None):
            self._auto_rules_project = location
            for var in self.auto_rule_vars.values():
                var.set(False)
        try:
            if not location:
                held = set(self.auto_rule_vars)
            elif only:
                from .site3d.rhino_auto import demoted_rules
                held = set(demoted_rules(location))
            else:
                from .site3d.auto_history import demoted_rules
                held = set(demoted_rules(location))
            message = '이 작업본에서 이전 검증에 실패한 규칙은 제안 전용입니다.' if location and held else ''
        except (OSError, ValueError, TypeError):
            held = set(self.auto_rule_vars)
            message = '선택 작업본의 보정 이력을 확인할 수 없어 관찰 모드를 유지합니다.'
        for key, check in self.auto_rule_widgets.items():
            if key in held:
                self.auto_rule_vars[key].set(False)
            check.state(['disabled' if key in held else '!disabled'])
        self.auto_rule_warning.configure(text=message)
        self.show_auto_rules()

    def show_auto_rules(self):
        count = sum(var.get() for var in self.auto_rule_vars.values())
        self.auto_rule_caption.set(f'이번 실행 · {count}개 규칙 허용' if count else '관찰 모드 · 제안만')

    def do_auto_rollback(self):
        if not self._can_run():
            return
        output = rhino_args(self)
        only = '--rhino-only' in output
        name = self.pick.get().strip()
        if name not in works():
            messagebox.showwarning(APP, '③에서 원복할 작업본을 선택하세요.')
            return
        base = Path(site_dir(name)) / '대지모델링'
        marker_name = 'Rhino완료.txt' if only else '완료.txt'
        runs = sorted(marker.parent for marker in base.glob('*/' + marker_name) if marker.is_file())
        if not runs:
            messagebox.showinfo(APP, '선택 작업본에 해당 출력 형식의 완료 결과가 없습니다.')
            return
        folder = runs[-1]
        try:
            if folder.resolve().parent != base.resolve():
                raise ValueError('선택한 결과가 현재 작업본 밖을 가리킵니다.')
            log = folder / ('Rhino자동보정.json' if only else '자동보정이력.json')
            audit = json.loads(log.read_text(encoding='utf-8-sig')) if log.is_file() else {}
        except (OSError, ValueError) as exc:
            messagebox.showwarning(APP, f'자동 보정 이력을 확인할 수 없습니다. {exc}')
            return
        if not isinstance(audit, dict) or audit.get('rollbackAvailable') is not True:
            messagebox.showinfo(APP, '이 작업본의 최신 완료 결과에는 원복할 자동 보정이 없습니다.')
            return
        kind = 'Rhino' if only else 'SketchUp'
        if not messagebox.askokcancel(APP, f'{name}\n{kind} 완료 결과 {folder.name}\n이 결과의 자동 보정 전 상태를 새 결과 폴더에 복원합니다.'):
            return
        if self.pick.get().strip() != name or rhino_args(self) != output:
            messagebox.showwarning(APP, '작업본이나 출력 형식이 달라졌습니다. 다시 확인하세요.')
            return
        args = ['rollback-auto', '--worksdir', work_dir(), '--pick', name, '--folder', str(folder)]
        if not only and hasattr(self, 'fast_view'):
            args.append('--fast-view' if self.fast_view.get() else '--no-fast-view')
        self.run(args + output,
                 '직전 자동 보정 원복 및 결과 검증 중…')

    def do_diagnose(self):
        if not self._can_run():
            return
        name = self.pick.get().strip()
        if name not in works():
            messagebox.showwarning(APP, '③에서 작업본을 선택하세요.')
            return
        base = Path(site_dir(name)) / '대지모델링'
        runs = sorted(marker.parent for marker in base.glob('*/완료.txt') if marker.is_file())
        if not runs:
            messagebox.showinfo(APP, '진단할 완료 결과가 없습니다. 먼저 ④ 대지 모델링을 실행하세요.')
            return
        folder = runs[-1]
        missing = [filename for filename in ('model.json', '대지모델.skp') if not (folder / filename).is_file()]
        if missing:
            messagebox.showwarning(APP, '최신 완료 결과의 필수 파일이 없습니다. ' + ', '.join(missing))
            return
        self.run(['diagnose', '--folder', str(folder), '--reuse'], '도시 진단 보고서 만드는 중…')

    def road_review(self,mode):
        if not self._can_run():
            return
        name=self.pick.get().strip()
        if not name or name not in works():
            messagebox.showwarning(APP,'③에서 작업본을 선택하세요.')
            return
        base=Path(site_dir(name))/'대지모델링'
        runs=sorted(p.parent for p in base.glob('*/완료.txt'))
        if not runs or not (runs[-1]/'도로보정기준.json').exists():
            messagebox.showinfo(APP,'최신 결과에 횡단보도 원본이 없습니다. ④에서 횡단보도를 선택하고 다시 생성하세요.')
            return
        folder=runs[-1]
        if mode=='map':
            os.startfile(folder/'횡단보도검토.html')
        elif mode=='view':
            from .site3d.photo_check import viewer
            viewer(self,folder)
        else:
            from .site3d.corrections import install
            path=filedialog.askopenfilename(title='도로 검토 지도에서 저장한 보정 파일 선택',filetypes=[('도로 보정','*.json')])
            if not path:
                return
            try:
                count=install(folder,path)
            except (ValueError,OSError,TypeError,KeyError) as exc:
                messagebox.showwarning(APP,str(exc))
                return
            messagebox.showinfo(APP,f'이 작업에 보정 {count}개를 기록했습니다. ④ 대지 모델링부터 반영됩니다. 기존 SKP는 유지합니다.')

    def photo_folder(self):
        name = self.pick.get().strip()
        if not name or name not in works():
            messagebox.showwarning(APP,'③ 작업본을 선택하세요.')
            return
        folder = os.path.join(site_dir(name),'정사영상')
        os.makedirs(folder,exist_ok=True)
        os.startfile(folder)

    def _detail_panel(self, parent, row):
        from .site3d.cost_display import DETAIL_MODES

        panel = ttk.Frame(parent)
        panel.grid(row=row,column=0,sticky='ew')
        ttk.Label(panel,text='표현 수준',style='Field.TLabel',width=11).grid(row=1,column=0,sticky='w')
        panel.columnconfigure(3, weight=1)
        self.detail_mode = tk.StringVar(master=parent, value=DETAIL_MODES['balanced'])
        levels = ttk.Combobox(panel, textvariable=self.detail_mode, values=list(DETAIL_MODES.values()),
                              state='readonly', width=10)
        levels.grid(row=1,column=1,sticky='w',padx=(10,7))
        self.b_detail_cost = ttk.Button(panel, text='생성 전 부담 보기', command=lambda: self.do_model(estimate=True))
        self.b_detail_cost.grid(row=1,column=2,sticky='w')
        view = ttk.Frame(panel)
        view.grid(row=1,column=3,sticky='w',padx=9)
        self.fast_view = tk.BooleanVar(master=parent, value=True)
        motion = ttk.Checkbutton(view, text='이동 중 화면 간소화', variable=self.fast_view)
        motion.pack(side='left')

        hint = ttk.Label(panel,style='Help.TLabel',wraplength=615,justify='left')
        hint.grid(row=2,column=0,columnspan=4,sticky='w',pady=(6,0))

        output = ttk.Frame(panel)
        output.grid(row=0,column=0,columnspan=4,sticky='w',pady=(0,9))
        ttk.Label(output,text='출력 형식',style='Field.TLabel',width=11).pack(side='left')
        self.rhino = tk.StringVar(master=parent, value=default_output())
        ttk.Combobox(output,textvariable=self.rhino,values=OUTPUT_FORMATS,
                     state='readonly',width=17).pack(side='left',padx=(10,0))
        self.b_rhino = ttk.Button(output, text='기존 결과 → 3DM', command=lambda: self.do_rhino())
        self.b_rhino.pack(side='left', padx=(6, 0))
        ttk.Button(output,text='출력 버전',style='Soft.TButton',command=lambda:self.data_settings(5)).pack(side='left',padx=(6,0))
        direct_level = tk.StringVar(master=parent, value=DETAIL_MODES['full'])
        def output_changed(*_):
            only = '--rhino-only' in rhino_args(self)
            levels.configure(textvariable=direct_level if only else self.detail_mode,
                             state='disabled' if only else 'readonly')
            motion.configure(state='disabled' if only else 'normal')
            self.b_detail_cost.configure(state='disabled' if only or getattr(self,'_job_active',False) else 'normal')
            if hasattr(self,'recent_model'):
                self.recent_model.configure(text='최근 3DM 열기' if only else '최근 SKP 열기')
            if hasattr(self,'auto_rule_widgets'):
                self.refresh_auto_rules(self.pick.get().strip())
            hint.configure(text='3DM만 저장하면 SketchUp을 실행하지 않습니다. 지원되는 Rhino에서 계획고·보정을 사용하세요.' if only else
                           '표현 수준과 간소화는 SKP에 적용합니다. 전개 면이 8만 개 미만이면 자동 간소화를 건너뜁니다.')
        self.rhino.trace_add('write',output_changed)
        output_changed()

        buildings = getattr(self,'extra_buildings',None)
        if buildings is None:
            buildings = ttk.Frame(panel)
            buildings.grid(row=3,column=0,columnspan=4,sticky='w')
        direct = ttk.Frame(buildings)
        direct.grid(row=0, column=0, sticky='w')
        self.vworld_buildings = tk.BooleanVar(master=parent, value=False)
        ttk.Checkbutton(direct, text='브이월드 3D 직접 조회',
                        variable=self.vworld_buildings, command=lambda: self._toggle_vworld_buildings()).pack(side='left')
        ttk.Button(direct, text='3D 미리보기', command=lambda: self.do_preview_vworld()).pack(side='left', padx=(8,0))
        ttk.Label(buildings, text='© 브이월드 · 대지 중심 400m 이내를 기준으로 조회합니다. 형상 저장에는 운영기관 승낙이 필요합니다.',
                  style="Help.TLabel",wraplength=615).grid(row=1,column=0,sticky='w')
        glb = ttk.Frame(buildings)
        glb.grid(row=2, column=0, sticky='w', pady=(5,0))
        self.building_glb_enabled = tk.BooleanVar(master=parent, value=False)
        self.building_glb_name = tk.StringVar(master=parent, value='선택 파일 없음')
        self.building_glb_path = None
        ttk.Checkbutton(glb, text='주변 건물 상세(GLB)', variable=self.building_glb_enabled,
                        command=lambda: self._toggle_building_glb()).pack(side='left')
        ttk.Button(glb, text='GLB 선택', command=lambda: self._choose_building_glb()).pack(side='left', padx=(5,0))
        ttk.Button(glb, text='해제', command=lambda: self._clear_building_glb()).pack(side='left', padx=(5,0))
        ttk.Label(buildings, textvariable=self.building_glb_name, style="Help.TLabel",wraplength=615).grid(row=3,column=0,sticky='w')
        ttk.Label(buildings, text='직접 조회와 GLB 중 하나만 선택하세요. 3dmap.kr GLB는 기본 파일명을 유지하세요.',
                  style="Help.TLabel",wraplength=615).grid(row=4,column=0,sticky='w')
        apply = ttk.Frame(buildings)
        apply.grid(row=5,column=0,sticky='w',pady=(4,0))
        ttk.Button(apply, text='기존 결과에 적용', command=lambda: self.do_apply_building_glb()).pack(side='left')
        ttk.Label(apply, text='model.json으로 사본을 만듭니다. 수동 편집은 반영되지 않습니다.',
                  style="Help.TLabel",wraplength=380).pack(side='left',padx=(6,0))

    def do_study(self):
        if self._can_run():
            folder=_model_folder(self)
            if folder:
                self.run(['study','--model',str(folder/'model.json')],'대지 검토 창을 닫으면 돌아옵니다.')

    def do_rhino_panel(self):
        if not self._can_run():
            return
        folder = _model_folder(self)
        if folder is not None:
            self.run(['rhino-panel', '--model', str(folder/'model.json')], 'Rhino 계획고·보정 창 여는 중…')

    def do_rhino(self):
        if not self._can_run():
            return
        types = [('대지 데이터 · 직접 생성','model.json')]
        if '--rhino-only' not in rhino_args(self):
            types.insert(0,('대지 데이터 또는 SketchUp','model.json *.skp'))
        selected = filedialog.askopenfilename(parent=self, title='지적도 및 대지 생성 대지 모델 선택 · 같은 폴더에 3DM 파일 저장',
                                              filetypes=types)
        if selected:
            option = '--model' if Path(selected).suffix.lower()=='.json' or '--rhino-only' in rhino_args(self) else '--skp'
            self.run(['rhino', option, selected], '3DM 파일 생성 및 재열기 검사 중…')

    def _toggle_vworld_buildings(self):
        if self.vworld_buildings.get():
            if not messagebox.askyesno(APP, '브이월드 운영기관으로부터 3D 건물 가공·저장 승낙을 받은 경우에만 사용할 수 있습니다.\n'
                                      '승낙을 받으셨습니까?', default=messagebox.NO, parent=self):
                self.vworld_buildings.set(False)
                return
            self._clear_building_glb()

    def _toggle_building_glb(self):
        if self.building_glb_enabled.get() and not self.building_glb_path:
            self._choose_building_glb()

    def _choose_building_glb(self):
        selected = filedialog.askopenfilename(parent=self, title='3dmap.kr에서 받은 GLB 선택',
                                              filetypes=[('GLB 모델','*.glb')])
        if selected:
            self.vworld_buildings.set(False)
            self.building_glb_path = selected
            self.building_glb_name.set(Path(selected).name)
        self.building_glb_enabled.set(bool(self.building_glb_path))

    def _clear_building_glb(self):
        self.building_glb_path = None
        self.building_glb_enabled.set(False)
        self.building_glb_name.set('선택 파일 없음')

    def do_preview_vworld(self):
        if not self._can_run():
            return
        folder = _model_folder(self)
        if folder is not None:
            self.run(['preview-vworld-buildings','--folder',str(folder)],'브이월드 3D 지도 여는 중…')

    def do_apply_building_glb(self):
        if not self._can_run():
            return
        glb = building_glb_args(self)
        if not glb:
            messagebox.showinfo(APP,'브이월드 3D 직접 조회를 켜거나 GLB 파일을 선택하세요.',parent=self)
            return
        folder = _model_folder(self)
        if folder is None:
            return
        view = '--fast-view' if self.fast_view.get() else '--no-fast-view'
        if glb == ['--vworld-buildings']:
            self.run(['apply-vworld-buildings','--folder',str(folder),view,*rhino_args(self)],
                     '브이월드 3D 조회 및 시각 사본 검증 중…')
        else:
            self.run(['apply-building-glb','--folder',str(folder),*glb,view,*rhino_args(self)],
                     '저장된 모델 입력으로 GLB 시각 사본 생성 및 검증 중…')

    def do_field_report(self):
        if not self._can_run():
            return
        source = filedialog.askopenfilename(title='전국 표본 검증결과.json 선택',
                                            filetypes=[('검증 결과 JSON', '*.json')])
        if source:
            self.run(['field-report', '--input', source, '--reuse'], '전국 표본 검증 보고서 만드는 중…')

    def do_replay_scene(self):
        if not self._can_run():
            return
        folder = _model_folder(self)
        if folder is None:
            return
        output = rhino_args(self)
        args = ['replay-scene', '--folder', str(folder), *scene_ui.arguments(self), *output]
        args.extend(detail_args(self, '--rhino-only' in output))
        if '--rhino-only' not in output:
            args.append('--fast-view' if self.fast_view.get() else '--no-fast-view')
        if self.run(args, '기존 자료로 대지 표현을 바꾼 사본 생성 중…'):
            self.scene_input = folder.resolve()
            self.scene_output = None
            self.b_scene_output.configure(state='disabled')

    def do_model(self, reopen=False, embed=False, request=False, estimate=False):
        only = '--rhino-only' in rhino_args(self)
        if only and estimate:
            messagebox.showinfo(APP,'생성 전 부담 보기는 SketchUp 전용입니다. 3DM은 전체 상세로 직접 저장합니다.')
            return
        name = self.pick.get().strip()
        if not name or name not in works():
            messagebox.showwarning(APP, '3단계에서 작업본을 선택하세요.')
            return
        args = ['model','--worksdir',work_dir(),'--pick',name,'--margin',self.pad3d.get()]
        if not only and hasattr(self, 'fast_view'):
            args.append('--fast-view' if self.fast_view.get() else '--no-fast-view')
        if not estimate and (only or not reopen or embed or request):
            args.extend(rhino_args(self))
        if reopen:
            args.append('--reopen')
            if request:
                if not messagebox.askokcancel(APP,'최근 완료 모델의 무료 정사영상 신청 화면을 엽니다. 로그인·신청 확인은 직접 진행하세요. 정사영상 폴더에 새로 받은 도엽을 15분 동안 기다렸다가 모델에 내장합니다.'):
                    return
                self.photo_folder()
                self.run(args+['--ngii-ortho'],'국토원 정사영상 신청 및 수신 대기…')
                return
            if embed:
                path = filedialog.askopenfilenames(title='최근 모델에 내장할 정사영상 · 저장 및 이동 권한이 있는 파일',filetypes=[('GeoTIFF','*.tif *.tiff')])
                if not path:
                    return
                args.extend(['--ortho',*path])
                self.run(args,'고해상도 모델 사본 생성 및 재열기 검사 중…')
                return
        else:
            args.extend(detail_args(self, only))
            args.extend(building_glb_args(self))
            args.extend(actual_ui.arguments(self))
            if self.shape3d.get() == '원형 반경(m)':
                radius = self.radius3d.get().strip()
                if not radius.isdecimal() or len(radius)>4 or not 1<=int(radius)<=MAX_RADIUS:
                    messagebox.showwarning(APP,f'원형 반경은 1~{MAX_RADIUS}m 정수로 입력하세요.')
                    return
                args.extend(['--radius',radius])
            if self.flat3d.get():
                args.append('--flat')
            elif getattr(self,'regional',None) and self.regional.get():
                args.append('--regional')
            if getattr(self,'ramps3d',None) and not self.ramps3d.get():
                args.append('--no-ramps')
            off = self.elements_off()
            if off:
                args.extend(['--off', ','.join(off)])
            args.extend(scene_ui.arguments(self))
            if hasattr(self, 'auto_rule_vars'):
                self.refresh_auto_rules(name)
            auto_rules = [key for key, var in getattr(self, 'auto_rule_vars', {}).items() if var.get()]
            if auto_rules:
                args.extend(['--auto-rules', ','.join(auto_rules)])
        if estimate:
            self.run([*args, '--estimate-cost'], '같은 설정의 직전 생성 부담 확인 중…')
            return
        started = self.run(args, ('Rhino 열기…' if only else 'SketchUp 열기…') if reopen else '대지 모델링 · 저장 및 검증 중…')
        if started and not reopen and auto_rules:
            for var in self.auto_rule_vars.values():
                var.set(False)
            self.show_auto_rules()

    def do_build(self):
        if not self._can_run():
            return
        name = self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '작업본을 고르십시오. 없으면 1단계부터 하십시오.')
            return
        from . import ordinance
        args = ['build','--worksdir',work_dir(),'--pick',name]
        sel = self.sb_pick.get() or SB_AUTO
        key = self._label_key(sel)
        sb, use = '', SB_TYPES[self.sb_use.get()]
        if sel == SB_MANUAL:
            try:
                sb = ','.join(map(str,ordinance.distances([self.sb_road.get(),self.sb_other.get()])))
            except ValueError:
                messagebox.showwarning(APP,'건축선과 인접대지경계선 거리를 0 이상 숫자로 모두 입력하세요.')
                return
            args += ['--setback',sb]
            sb_mode = 'manual'
        elif key:
            args += ['--ordinance',key]
            sb_mode = 'pick:'+key
        else:
            args += ['--setback-use',use]
            sb_mode = 'auto'
        if self.project.get().strip():
            args += ['--project', self.project.get().strip()]
        rad = None
        if not self.rad_auto.get():          # 추천보다 넓게(또는 좁게) 보고 싶을 때만
            try:
                rad = float(self.rad.get())
                if rad <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showwarning(APP, '주변 범위는 m 단위 숫자로 적으십시오. 예: 1000\n'
                                            '추천대로 하려면 [추천대로]에 체크하십시오.')
                return
            args += ['--radius', _num(rad)]
        mode = self.sheet_mode()
        if mode == '':
            messagebox.showwarning(APP, '전체 도곽과 개별 도곽 중 하나는 골라야 합니다.')
            return
        if mode:
            args += ['--sheets', mode]
        scale = None
        if self.scale_pick.get() not in ('', SCALE_AUTO):      # 사용자가 고정한 축척
            scale = int(self.scale_pick.get().split('/')[1])
            args += ['--scale', str(scale)]
        each = None
        if mode in ('all', 'each') and self.each_pick.get() not in ('', SCALE_AUTO):
            each = int(self.each_pick.get().split('/')[1])       # 개별 도곽 축척 고정
            args += ['--scale-each', str(each)]
        if self.ex_compare.get():
            args.append('--compare-topo')
        args += ['--aerial' if self.ex_aerial.get() else '--no-aerial']
        args += ['--shot3d' if self.ex_3d.get() else '--no-shot3d']
        if self.ex_aerial.get() and self.ex_photo.get():
            args.append('--aerial-sheet')
        if self.ex_3d.get():
            args += ['--view-direction',{'동서남북':'compass','대지 대각선':'diagonal',
                                         '대지 정면':'cardinal'}[self.view_mode.get()]]
        if not self.ex_ole.get():
            args.append('--no-embed')
        drop = tuple(k for k, v in (('radius', rad), ('scale', scale), ('each', each)) if not v)
        if self.run(args, '도면을 만드는 중…', job_pick=name):
            save_memo(name, drop=drop, setback=sb, sb_use=use, sb_mode=sb_mode, sheets=mode, each=each,
                      project=self.project.get().strip(), radius=rad, scale=scale)

    def offer_migrate(self):
        """옛 평평한 구조가 남아 있으면 대지별 폴더로 옮기겠냐고 묻는다."""
        old = (glob.glob(os.path.join(work_dir(), '작업본_*.*'))
               + [p for p in glob.glob(os.path.join(work_dir(), '출력_*')) if os.path.isdir(p)])
        if not old:
            return
        if not messagebox.askyesno(
                APP,
                f'옛 방식으로 흩어져 있는 항목 {len(old)}개를 찾았습니다.\n\n'
                '대지마다 폴더를 만들어 그 안에 넣을까요?\n'
                '  작업/<대지이름>/작업본.dxf\n'
                '  작업/<대지이름>/<날짜>_출력/\n\n'
                '파일 내용은 건드리지 않고 자리만 옮깁니다.'):
            return
        self.run(['migrate', '--dir', work_dir(), '--go'], '정리하는 중…')

    # ---------------------------------------------------------------- 조례
    def refresh_ord(self):
        """조례 표를 다시 읽어 선택 목록을 채운다. 등록하고 나면 바로 보인다."""
        from . import ordinance
        self._ord = {r['지자체']: r for r in ordinance.entries()}
        self._ord_keys = list(self._ord)
        cur = self.sb_pick.get()
        self.sb_pick['values'] = [SB_AUTO] + [self._ord_label(k) for k in self._ord_keys] + [SB_MANUAL]
        if cur:
            k = self._label_key(cur)          # 값이 바뀌어 라벨이 달라졌으면 새 라벨로
            if k:
                self.sb_pick.set(self._ord_label(k))

    def _ord_label(self, key):
        r = self._ord.get(key) or {}
        if r.get('건축선') is None:
            return f'{key} (공지 미등록)'
        return f"{key}  {_num(r['건축선'])} / {_num(r['인접대지경계선'])} m"

    def _label_key(self, label):
        for k in getattr(self, '_ord_keys', []):
            if label == self._ord_label(k):
                return k
        return None

    def _set_sb(self, road, other, editable):
        for ent, val in ((self.sb_road, road), (self.sb_other, other)):
            ent.configure(state='normal')
            ent.delete(0, 'end')
            ent.insert(0, _num(val))
            ent.configure(state='normal' if editable else 'disabled')

    def _site_addr(self):
        """자동 찾기에 쓸 주소. 1단계에서 적은 주소를 기억해 두었고, 없으면 작업 이름."""
        name = self.pick.get().strip()
        return load_memo().get(name, {}).get('addr') or name

    def show_sb(self):
        """고른 조례에 따라 공지 칸과 '어디서 온 값인지'를 맞춘다."""
        from . import ordinance
        sel = self.sb_pick.get() or SB_AUTO
        self.sb_use.configure(state='readonly' if sel==SB_AUTO else 'disabled')
        if sel == SB_MANUAL:
            for ent in (self.sb_road,self.sb_other):
                ent.configure(state='normal')
            self.sb_from.configure(text='직접 입력한 두 거리를 적용합니다.')
            return
        if sel == SB_AUTO:
            name = self.pick.get().strip()
            token = (name,work_mtime(name),self.sb_use.get())
            if self._sb_preview and self._sb_preview[0]==token:
                road,other,note = self._sb_preview[1]
            else:
                road,other = '', ''
                note = '도면을 만들 때 토지이음 별표에서 확인합니다. 단일 주거지역 일반 기준이며 특례는 직접 입력하세요.'
            self._set_sb(road,other,editable=False)
            self.sb_from.configure(text=note)
            return
        key = self._label_key(sel)
        r = self._ord.get(key) or {}
        if r.get('건축선') is None or r.get('인접대지경계선') is None:
            self._set_sb('','',editable=False)
            self.sb_from.configure(text='등록된 공지 거리 없음 · 공지선 생략')
            return
        self._set_sb(r['건축선'],r['인접대지경계선'],editable=False)
        self.sb_from.configure(text=f"{key} · 공동주택 등록값 · {r.get('기준일','')} {r.get('근거','')}")

    def ord_list(self):
        """등록된 조례 목록. 검색하고 골라 쓰거나 새로 등록한다."""
        from . import ordinance
        w = tk.Toplevel(self)
        w.title('조례 목록')
        w.transient(self.winfo_toplevel())
        w.geometry('760x380')
        f = ttk.Frame(w, padding=10)
        f.pack(fill='both', expand=True)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(1, weight=1)
        ttk.Label(f, text='검색').grid(row=0, column=0, sticky='w')
        q = ttk.Entry(f)
        q.grid(row=0, column=1, sticky='ew', padx=6)
        ttk.Label(f, text='지자체·용도지역·근거 어디든. 서울시 = 서울특별시', foreground='#777'
                  ).grid(row=0, column=2, sticky='w')
        cols = ('지자체', '건축선', '인접대지', '용도지역 건폐율/용적률', '기준일', '근거')
        tv = ttk.Treeview(f, columns=cols, show='headings', selectmode='browse')
        for c, wd in zip(cols, (150, 55, 65, 200, 85, 220)):
            tv.heading(c, text=c)
            tv.column(c, width=wd, anchor='w', stretch=(c in ('근거', '용도지역 건폐율/용적률')))
        tv.grid(row=1, column=0, columnspan=3, sticky='nsew', pady=(8, 0))
        sc = ttk.Scrollbar(f, command=tv.yview)
        sc.grid(row=1, column=3, sticky='ns', pady=(8, 0))
        tv.configure(yscrollcommand=sc.set)
        msg = ttk.Label(f, text='', foreground='#777')
        msg.grid(row=3, column=0, columnspan=3, sticky='w', pady=(6, 0))

        def fill(*_):
            self.refresh_ord()
            s = q.get().strip()
            tv.delete(*tv.get_children())
            n = 0
            for r in ordinance.entries():
                hay = ' '.join(str(r.get(k) or '') for k in r)
                if s and s not in hay and ordinance.norm(s) not in ordinance.norm(hay):
                    continue
                tv.insert('', 'end', iid=r['지자체'], values=(
                    r['지자체'], _num(r['건축선']) if r['건축선'] is not None else '-',
                    _num(r['인접대지경계선']) if r['인접대지경계선'] is not None else '-',
                    r['용도지역'] or '-', r['기준일'] or '', r['근거'] or ''))
                n += 1
            msg.configure(text=f'{n}건' + ('' if n else ' — 없으면 [새로 등록]'))
            kids = tv.get_children()
            if kids:
                tv.selection_set(kids[0])

        def use(*_):
            sel = tv.selection()
            if not sel:
                return
            self.sb_pick.set(self._ord_label(sel[0]))
            self.show_sb()
            w.destroy()

        def new():
            self.reg_ordinance(q.get().strip(), after=fill)

        b = ttk.Frame(f)
        b.grid(row=2, column=0, columnspan=3, sticky='w', pady=(8, 0))
        ttk.Button(b, text='이 조례 쓰기', command=use).pack(side='left')
        ttk.Button(b, text='자동(주소로 찾기)으로', command=lambda: (
            self.sb_pick.set(SB_AUTO), self.show_sb(), w.destroy())).pack(side='left', padx=6)
        ttk.Button(b, text='새로 등록', command=new).pack(side='left')
        ttk.Button(b, text='닫기', command=w.destroy).pack(side='left', padx=6)
        q.bind('<KeyRelease>', fill)
        q.bind('<Return>', use)
        tv.bind('<Double-1>', use)
        fill()
        q.focus_set()

    def reg_ordinance(self, sido='', after=None):
        """토지이음에서 본 공동주택 기준을 지자체별로 등록한다. 다음부터 자동이 된다."""
        w = tk.Toplevel(self)
        w.title('대지안의 공지 조례 등록')
        w.transient(self.winfo_toplevel())
        f = ttk.Frame(w, padding=10)
        f.pack(fill='both', expand=True)
        ttk.Label(f, justify='left', text=(
            '토지이음 [행위제한내용설명 > 건축선]의 공동주택 기준을 넣으십시오.\n'
            '지자체 이름은 주소에 들어가는 이름으로. 서울시·서울특별시처럼 줄여 써도 맞춥니다.\n'
            '같은 지자체를 다시 등록하면 값을 바꿉니다.')
        ).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        ttk.Label(f, text='지자체').grid(row=1, column=0, sticky='w')
        e_sido = ttk.Entry(f, width=28)
        e_sido.grid(row=1, column=1, sticky='w', padx=6)
        e_sido.insert(0, sido)
        self._after_reg = after
        ttk.Label(f, text='예: 성남시 중원구 · 인천광역시', foreground='#777'
                  ).grid(row=2, column=1, sticky='w', padx=6)
        ttk.Label(f, text='건축선').grid(row=3, column=0, sticky='w', pady=(6, 0))
        e_r = ttk.Entry(f, width=8)
        e_r.grid(row=3, column=1, sticky='w', padx=6, pady=(6, 0))
        ttk.Label(f, text='인접대지경계선').grid(row=4, column=0, sticky='w', pady=(6, 0))
        e_o = ttk.Entry(f, width=8)
        e_o.grid(row=4, column=1, sticky='w', padx=6, pady=(6, 0))
        ttk.Label(f, text='근거 조문').grid(row=5, column=0, sticky='w', pady=(6, 0))
        e_n = ttk.Entry(f, width=40)
        e_n.grid(row=5, column=1, sticky='w', padx=6, pady=(6, 0))

        def go():
            if not (e_sido.get().strip() and e_r.get().strip() and e_o.get().strip()):
                messagebox.showwarning(APP, '지자체·건축선·인접대지경계선을 채우십시오.', parent=w)
                return
            args = ['ordinance', '--sido', e_sido.get().strip(),
                    '--setback', f'{e_r.get().strip()},{e_o.get().strip()}',
                    '--asof', __import__('datetime').date.today().isoformat()]
            if e_n.get().strip():
                args += ['--note', e_n.get().strip()]
            w.destroy()
            self.run(args, '조례 등록 중…')

        ttk.Button(f, text='등록', command=go).grid(row=6, column=1, sticky='w',
                                                  padx=6, pady=(10, 0))

    def do_doctor(self):
        self.run(['doctor'], '점검 중…')

    def open_work(self):
        name = self.pick.get().strip()
        p = os.path.join(site_dir(name), '작업본.dxf')
        dwg = p[:-4] + '.dwg'
        if os.path.exists(dwg) and (not os.path.exists(p) or os.path.getmtime(dwg) > os.path.getmtime(p)):
            p = dwg
        if os.path.exists(p):
            from . import cad_versions
            try:
                cad_versions.open_file(p)
            except (OSError,ValueError) as exc:
                messagebox.showwarning(APP,preferences.safe_message(exc))
        else:
            messagebox.showwarning(APP, '작업본이 없습니다.')

    def do_embed(self):
        if not self.out_dir:
            messagebox.showwarning(APP, '먼저 [③ 도면 만들기]를 하십시오.')
            return
        if not messagebox.askokcancel(APP,
                '외부 참조로 만든 도면에만 필요합니다. 모든 GstarCAD 창을 닫은 후 사본을 만들까요?\n\n'
                '가장 최근 DXF에서 별도 DWG를 만듭니다. 기존 DWG의 수동 편집은 반영되지 않습니다.\n'
                'PowerShell로 GstarCAD를 실행하며 그림으로 클립보드를 덮어씁니다. '
                '클립보드 기록이나 기기 간 동기화에 그림이 남을 수 있습니다.\n\n'
                '그림을 내장할 권한이 있고 이 PC에서 처리가 허용된 경우에만 계속하세요.',
                default=messagebox.CANCEL,parent=self):
            return
        self.run(['embed', '--out', self.out_dir], '그림을 DWG 에 넣는 중…')

    def open_out(self):
        """방금 만든 결과 폴더."""
        self._show(self.out_dir, '아직 만든 결과가 없습니다.')

    def open_pick_out(self):
        """고른 작업본의 결과 폴더. 예전에 만든 것도 열린다."""
        name = self.pick.get().strip()
        if not name:
            messagebox.showwarning(APP, '작업본을 고르십시오.')
            return
        d = site_dir(name)
        outs = sorted((p for p in glob.glob(os.path.join(d, '*_출력*'))
                       if os.path.isdir(p)), key=os.path.getmtime, reverse=True)
        self._show(outs[0] if outs else d,
                   f"'{name}' 폴더가 없습니다. 3단계를 먼저 하십시오.")

    def open_workdir(self):
        os.makedirs(work_dir(), exist_ok=True)
        self._show(work_dir(), '작업 폴더가 없습니다.')

    def open_assets(self):
        self._show(assets_dir(),
                   'assets 폴더가 없습니다. 도곽 DXF 를 둘 곳입니다.')

    def open_cfg(self):
        self._show(config_dir(), 'config 폴더가 없습니다.')

    def _show(self, path, missing):
        """폴더를 탐색기 새 창으로 연다.

        os.startfile 은 윈도우 11에서 기존 창의 **배경 탭**으로 열려 안 열린 것처럼
        보인다. explorer /n 은 제 창을 띄운다.
        """
        if not (path and os.path.isdir(path)):
            messagebox.showinfo(APP, missing)
            return
        try:
            # 경로에 쉼표가 있으면(이 작업 폴더가 그렇다) 탐색기가 인자 구분자로 읽는다.
            # 따옴표로 감싼 문자열 한 줄로 넘겨야 제 경로로 간다.
            subprocess.Popen('explorer /n,"%s"' % os.path.normpath(path),env=preferences.public_env())
        except Exception:
            os.startfile(path)


def _set_icon(root):
    """창·작업표시줄 아이콘(지도 + 위치 핀). 작업표시줄이 파이썬 아이콘 대신 이것을 쓰게 앱 ID 를 따로 준다."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('SitePlan.Desktop')
    except Exception:
        pass
    try:
        root.iconbitmap(default=os.path.join(here, 'icon.ico'))
    except Exception:
        try:
            root.iconphoto(True, tk.PhotoImage(file=os.path.join(here, 'icon.png')))
        except Exception:
            pass


def build_window(root):
    """Mount the four pages in a shared workspace."""
    return App(root)


def main():
    preferences.start()
    root = tk.Tk()
    _set_icon(root)
    root.title(f'{APP}  v{__version__}')
    root.geometry(f'{min(926,root.winfo_screenwidth()-30)}x{min(853,root.winfo_screenheight()-90)}')
    root.minsize(760, min(590,root.winfo_screenheight()-90))
    ui=build_window(root)
    if preferences.problem or not (preferences.directory()/preferences.NAME).is_file():
        root.after(250,ui.data_settings)
    root.mainloop()


if __name__ == '__main__':
    main()
