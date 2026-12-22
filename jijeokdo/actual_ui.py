"""Local data selections for both ways of creating the common site model."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .site3d.actual import CITY, DEFAULTS, LABELS, default_dir
from .workspace_ui import button, card, strip


def arguments(app):
    args = []
    for key, enabled in getattr(app, 'actual_enabled', {}).items():
        if enabled.get() and app.actual_paths.get(key):
            args.extend(['--actual-'+key, str(app.actual_paths[key])])
    if '--actual-trees' in args and app.registered_only.get():
        args.append('--registered-trees-only')
    if '--actual-trees' in args and getattr(app, 'tree_priority', None) and app.tree_priority.get():
        args.append('--tree-priority')
    return args


def caption(app):
    args = arguments(app)
    active = [name for key, name in [('heights','대장 높이'),('trees','가로수'),('survey','가로등·실측'),
                                    ('sizes','수목 치수'),('measured','건물·등주'),('water','관측 수위')]
              if '--actual-'+key in args]
    return ' · '.join(active) if active else '선택 안 함 · 기존 방식 유지'


def panel(app, page, row):
    box = card(page,row)
    box.columnconfigure(0,weight=1)
    head = strip(box,0)
    body = strip(box,1,10)
    body.grid_remove()

    def toggle():
        if body.grid_info():
            body.grid_remove()
            knob.configure(text='실제자료  ＋')
        else:
            body.grid()
            knob.configure(text='실제자료  －')

    knob = button(head,'실제자료  ＋',toggle,'Soft')
    app.actual_toggle = knob
    summary = ttk.Label(head, style='Help.TLabel',wraplength=320)
    summary.pack(side='left',padx=5)
    app.actual_enabled, app.actual_paths = {}, {}
    app.registered_only = tk.BooleanVar(master=app, value=True)
    app.tree_priority = tk.BooleanVar(master=app, value=True)
    labels = {}

    def refresh():
        summary.configure(text=caption(app))
        for k, label in labels.items():
            path = app.actual_paths.get(k)
            label.configure(text=(path.name if path else '파일 없음'),style='Note.TLabel' if path else 'Help.TLabel')

    def choose(k):
        path = filedialog.askopenfilename(parent=app,title=LABELS[k]+' 자료 선택',
                filetypes=[('공공·측량 자료', '*.xlsx *.csv' if k=='trees' else '*.csv')])
        if path:
            app.actual_paths[k] = Path(path)
        app.actual_enabled[k].set(bool(app.actual_paths.get(k)))
        refresh()

    def check(k):
        if app.actual_enabled[k].get() and not app.actual_paths.get(k):
            choose(k)
        refresh()

    for i,(k,text) in enumerate(LABELS.items()):
        path = default_dir()/DEFAULTS[k]
        enabled = app.actual_enabled[k] = tk.BooleanVar(master=app,value=k in CITY and path.is_file())
        if path.is_file():
            app.actual_paths[k] = path
        ttk.Checkbutton(body,text=text,variable=enabled,command=lambda key=k:check(key)).grid(
            row=i,column=0,sticky='w',padx=(0,16))
        ttk.Button(body,text='파일 선택',command=lambda key=k:choose(key)).grid(
            row=i,column=1,pady=2,sticky='w')
        labels[k] = ttk.Label(body,wraplength=300)
        labels[k].grid(row=i,column=2,padx=12,sticky='w')

    def restore():
        app.actual_paths.clear()
        for k, name in DEFAULTS.items():
            path = default_dir()/name
            if path.is_file():
                app.actual_paths[k] = path
            app.actual_enabled[k].set(k in CITY and path.is_file())
        app.registered_only.set(True)
        app.tree_priority.set(True)
        refresh()

    ttk.Checkbutton(body,text='가로수 등록점이 채택되면 추정 가로수는 제외',
                    variable=app.registered_only).grid(row=len(LABELS),column=0,columnspan=3,sticky='w',pady=(8,0))
    ttk.Checkbutton(body,text='등록 가로수 우선  ·  3m 이내 겹친 추정 가로등 제외',
                    variable=app.tree_priority).grid(row=len(LABELS)+1,column=0,columnspan=3,sticky='w')
    ttk.Label(body,style='Help.TLabel',wraplength=600,justify='left',
              text='①·④에 공통 적용합니다. 수목 치수는 등록점과 대조하며, 수위는 새 모델에만 적용합니다. '
                   '결과 폴더의 실측양식을 쓸 수 있습니다. 사본은 수동 편집을 복사하지 않습니다.').grid(
                       row=len(LABELS)+2,column=0,columnspan=3,sticky='w',pady=(3,8))
    app.reload_actual = restore
    app.b_actual = ttk.Button(head,text='실제자료 사본 만들기',command=lambda:apply_saved(app))
    app.b_actual.pack(side='right')
    ttk.Button(body,text='기본 자료로 복귀',command=restore,style='Quiet.TButton').grid(
        row=len(LABELS)+3,column=0,columnspan=3,sticky='w')
    refresh()


def apply_saved(app):
    from .app import _model_folder, rhino_args
    if not app._can_run():
        return
    options = arguments(app)
    if not options:
        messagebox.showwarning('실제자료','먼저 실제자료 파일을 선택하세요.',parent=app)
        return
    if '--actual-water' in options:
        messagebox.showinfo('관측 수위','관측 수위는 지형을 다시 계산하는 새 모델에서만 적용됩니다. '
                            '사본을 만들려면 하천 수위 선택을 해제하세요.',parent=app)
        return
    folder = _model_folder(app)
    if folder is None:
        return
    if '--actual-heights' in options:
        if all((folder/n).is_file() for n in ('LT_C_BLDGINFO.json','LT_C_SPBD.json')):
            options.extend(['--outlines',str(folder)])
        else:
            choice = messagebox.askyesnocancel('건축물대장 대조',
                '기존 결과의 건물과 주소 윤곽을 브이월드 2D에서 다시 조회할까요?\n'
                '아니요를 선택하면 건물 높이를 유지하고 다른 자료만 대조합니다.', parent=app)
            if choice is None:
                return
            if choice:
                options.append('--query-outlines')
    fast = '--fast-view' if app.fast_view.get() else '--no-fast-view'
    app.run(['apply-actual','--folder',str(folder),*options,fast,*rhino_args(app)],
            '실제자료 대조와 사본 검증 중…')
