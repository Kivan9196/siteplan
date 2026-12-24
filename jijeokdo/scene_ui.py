"""Scene selection shared by the model page and the parcel picker."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from . import city_ui
from .workspace_ui import ACCENT, FONT, INK, PAPER


MODES = {'geometry': '입체 모델링', 'projection': '영상 투영'}
CHOICE = '_대지표현.txt'
AUTO_MAP = '자체 지도  ·  항공사진 없이 자동 생성'


def load_mode(work):
    try:
        value = (Path(work) / CHOICE).read_text(encoding='utf8').strip()
    except (OSError, UnicodeError):
        return 'geometry'
    return value if value in MODES else 'geometry'


def setup(app, work_dir):
    """Remember the mode only. Never write the user's imagery paths to settings."""
    app.scene_mode = tk.StringVar(master=app, value=load_mode(work_dir()))
    app.scene_images = ()
    app.scene_source = tk.StringVar(master=app, value=AUTO_MAP)

    def save(*_):
        if app.scene_mode.get() not in MODES:
            return
        try:
            directory = Path(work_dir())
            directory.mkdir(parents=True, exist_ok=True)
            (directory / CHOICE).write_text(app.scene_mode.get(), encoding='utf8')
        except OSError:
            pass  # Read-only projects may still use the choice for this session.

    app.scene_mode.trace_add('write', save)


def set_images(app, files=()):
    app.scene_images = tuple(str(p) for p in files)
    if not files:
        app.scene_source.set(AUTO_MAP)
        return
    label = Path(files[0]).name
    if len(label) > 21:
        label = label[:10] + '…' + label[-9:]
    count = f' 외 {len(files)-1}장' if len(files)>1 else ''
    app.scene_source.set(label + count)


def arguments(app):
    extra = city_ui.arguments(app)
    variable = getattr(app, 'scene_mode', None)
    mode = variable.get() if variable is not None else 'geometry'
    if mode != 'projection':
        return ['--scene-mode', 'geometry', '--plain']+extra
    files = getattr(app, 'scene_images', ())
    return ['--scene-mode', mode] + extra + (['--ortho', *files] if files else [])


class SceneChoice(ttk.Frame):
    """Two native radio controls and optional project-local imagery."""
    def __init__(self, parent, app, *, compact=False):
        super().__init__(parent)
        self.app = app
        self.compact = compact
        self.columnconfigure(0, weight=1)
        style = ttk.Style(self)
        style.configure('Scene.TRadiobutton', padding=(12, 7), font=(FONT, -14, 'bold'),
                        foreground=INK, background='#f1f5f6', indicatorcolor=PAPER)
        style.map('Scene.TRadiobutton', background=[('selected', '#d9f3eb'), ('active', '#eaf7f4')],
                  foreground=[('selected', '#005b4d'), ('active', ACCENT)],
                  indicatorcolor=[('selected', ACCENT)], bordercolor=[('selected', ACCENT)])
        row = ttk.Frame(self)
        row.grid(row=0, column=0, sticky='ew')
        ttk.Label(row, text='대지 표현', style='Field.TLabel', width=11).pack(side='left', padx=(0,10))
        self.options = {}
        for key, label in MODES.items():
            option = ttk.Radiobutton(row, text=label, value=key, variable=app.scene_mode, width=10,
                                     style='Scene.TRadiobutton', cursor='hand2')
            option.pack(side='left', padx=(0,4))
            self.options[key] = option
        self.caption = ttk.Label(row, style='Help.TLabel', wraplength=286, justify='left')
        self.caption.pack(side='left', padx=(7,0))

        self.images = source = ttk.Frame(self)
        source.grid(row=1, column=0, sticky='ew', pady=(6,0))
        ttk.Label(source, text='투영 자료', style='Field.TLabel', width=11).pack(side='left', padx=(0,10))
        self.b_choose = ttk.Button(source, text='정사영상 선택', style='Soft.TButton',
                                   cursor='hand2', command=self.choose)
        self.b_choose.pack(side='left')
        self.b_reset = ttk.Button(source, text='자체 지도로', cursor='hand2',
                                  command=lambda: set_images(app))
        self.source_label = ttk.Label(source, textvariable=app.scene_source,
                                      style='Note.TLabel', wraplength=284)
        self.source_label.pack(side='left', padx=(10,0))
        if not compact:
            self.note = ttk.Label(self, style='Help.TLabel', wraplength=620, justify='left')
            self.note.grid(row=2, column=0, sticky='w', pady=(5,0))
            city_ui.controls(self,app)
        self._traces = [(v, v.trace_add('write', self.update_mode))
                        for v in (app.scene_mode, app.scene_source)]
        self.bind('<Destroy>', self._release, add='+')
        self.update_mode()

    def _release(self, event):
        if event.widget == self:
            for variable, trace in self._traces:
                variable.trace_remove('write', trace)

    def choose(self):
        files = filedialog.askopenfilenames(
            parent=self.winfo_toplevel(), title='모델에 저장·가공할 권한이 있는 정사영상 선택 · 여러 장 가능',
            filetypes=[('GeoTIFF', '*.tif *.tiff')])
        if files:
            set_images(self.app, files)

    def update_mode(self, *_):
        if self.app.scene_mode.get() == 'projection':
            self.images.grid()
            if self.app.scene_images:
                self.b_reset.pack(side='left', before=self.source_label, padx=(4,0))
            else:
                self.b_reset.pack_forget()
            self.caption.configure(text='조감용  ·  주변 보도와 노면표시를 투영')
            note = '도로·블록·건물은 입체입니다. 보도와 노면표시가 적으면 투영본이 더 클 수 있습니다.'
        else:
            self.images.grid_remove()
            self.caption.configure(text='편집용  ·  항공사진 없이 입체로 분리')
            note = '도로·블록과 자료가 있는 녹지, 선택한 보도와 노면표시를 각각 입체로 만듭니다.'
        if not self.compact:
            self.note.configure(text=note)
