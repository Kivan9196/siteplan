"""Interactive parcel selection on the actual cadastral polygons, north up."""
import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

from shapely import get_parts, STRtree
from shapely.geometry import Point, box

from . import parcel_run as parcels
from .workspace_ui import ACCENT, BASE, LINE, PAPER
from .site3d.extent import MAX_RADIUS
from .site3d.elements import MARK_KEYS


class Picker(tk.Toplevel):
    def __init__(self,app,works):
        super().__init__(app)
        self.title('지적도 및 대지 생성  |  필지 선택 · 지적도 + 대지 모델')
        self.transient(app.winfo_toplevel())
        self.app,self.works = app,Path(works)
        self.address = app.addr.get().strip()
        self.result = queue.Queue()
        self.lots,self.selected = {},set()
        self.radius = tk.StringVar(value=app.radius3d.get())
        base = re.sub(r'[\\/:*?"<>|]', '',app.name.get().strip() or self.address).strip(' .')
        base = base[:50] or '지적도'
        name = base
        i = 1
        while (self.works/name).exists():
            i += 1
            name = f'{base}_{i}'
        self.name = tk.StringVar(value=name)
        self.columnconfigure(0,weight=1)
        self.rowconfigure(1,weight=1)
        self.geometry(f'{min(890,self.winfo_screenwidth()-36)}x{min(758,self.winfo_screenheight()-94)}')
        self.minsize(730,min(560,self.winfo_screenheight()-94))
        self.configure(background=PAPER)
        bar = ttk.Frame(self,padding=(18,12))
        bar.grid(sticky='ew')
        self.title_text = ttk.Label(bar,style='Title.TLabel',wraplength=540,
                                    text='브이월드에서 주소와 지적도를 확인하고 있습니다.')
        self.title_text.pack(side='left')
        self.expand = ttk.Button(bar,text='주변 더 보기',command=self.widen,state='disabled',
                                 style='Soft.TButton',cursor='hand2')
        self.expand.pack(side='right')
        self.canvas = c = tk.Canvas(self,width=680,height=390,background=BASE,highlightthickness=1,
                                    highlightbackground=LINE,cursor='crosshair')
        c.grid(row=1,column=0,sticky='nsew',padx=18)
        c.bind('<Configure>',self.redraw)
        c.bind('<Button-1>',self.choose)
        c.bind('<MouseWheel>',self.zoom)
        c.bind('<Button-3>',lambda e:c.scan_mark(e.x,e.y))
        c.bind('<B3-Motion>',lambda e:c.scan_dragto(e.x,e.y,gain=1))
        c.bind('<Motion>',self.hover)
        foot = ttk.Frame(self,padding=(18,6,18,14))
        foot.grid(row=2,column=0,sticky='ew')
        foot.columnconfigure(0,weight=1)
        self.hint = ttk.Label(foot,style='Help.TLabel',wraplength=650,
                              text='클릭으로 필지 추가·해제   /   휠로 확대·축소   /   오른쪽 드래그로 이동')
        self.hint.grid(sticky='w')
        self.summary = ttk.Label(foot,style='Accent.TLabel',wraplength=650)
        self.summary.grid(sticky='w',pady=(4,9))
        ttk.Separator(foot).grid(sticky='ew',pady=(0,10))
        inputs = ttk.Frame(foot)
        inputs.grid(sticky='ew')
        inputs.columnconfigure(0,weight=1)
        for i, title in enumerate(('작업 이름', '생성 반경 (m)', '출력 형식')):
            ttk.Label(inputs,text=title,style='Field.TLabel').grid(row=0,column=i,sticky='w',pady=(0,5))
        ttk.Entry(inputs,textvariable=self.name,width=14).grid(row=1,column=0,sticky='ew',padx=(0,14))
        ttk.Combobox(inputs,textvariable=self.radius,width=8,
                     values=(100,200,300,500,750,1000,1500,2000,3000)).grid(row=1,column=1,padx=(0,14))
        from .app import OUTPUT_FORMATS
        ttk.Combobox(inputs,textvariable=app.rhino,values=OUTPUT_FORMATS,
                     state='readonly',width=17).grid(row=1,column=2,padx=(0,14))
        self.go = ttk.Button(inputs,text='지적도 + 3D 생성',command=self.start,state='disabled',
                             style='Action.TButton',cursor='hand2')
        self.go.grid(row=1,column=3)
        # A new parcel selection must never inherit consent from another project.
        from .site3d.auto_rules import RULES
        rules = ttk.Frame(foot)
        rules.grid(sticky='w',pady=(5,0))
        ttk.Label(rules,text='이번 새 작업의 자동 보정',style='Field.TLabel').pack(side='left')
        self.auto_rule_vars = {}
        for key,label in RULES.items():
            var = tk.BooleanVar(master=self,value=False)
            self.auto_rule_vars[key] = var
            ttk.Checkbutton(rules,text=label,variable=var).pack(side='left',padx=(8,0))
        mode = '평지' if app.flat3d.get() else ('표고 부족 시 광역 지형(조감용)' if app.regional.get() else '수치지형도·서울시 표고만')
        marks = len(set(MARK_KEYS)-set(app.elements_off()))
        ttk.Label(foot,style='Help.TLabel',wraplength=670,text=f'④ 설정   ·   {mode}   ·   노면표시 {marks}/13종   ·   지도 확대·축소는 생성 반경에 영향을 주지 않습니다.').grid(sticky='w',pady=(6,0))
        from .app import building_glb_args
        from .actual_ui import arguments, caption
        if arguments(app):
            ttk.Label(foot,text='실제자료   ·   '+caption(app),style='Note.TLabel').grid(sticky='w')
        glb = building_glb_args(app)
        if glb == ['--vworld-buildings']:
            ttk.Label(foot, text='주변 건물 상세 · 브이월드 3D 직접 조회').grid(sticky='w')
        elif glb:
            ttk.Label(foot, text=f'주변 건물 상세(GLB) · {Path(glb[-1]).name}',
                      wraplength=650).grid(sticky='w')
        self.radius.trace_add('write',self.update_info)
        self.bind('<Escape>',lambda e:self.destroy())
        self.grab_set()
        self.fetch(180)

    def fetch(self,reach):
        from .disclosure import permit
        if not permit(self.app, "map"):
            return
        self.go.configure(state='disabled')
        self.expand.configure(state='disabled')
        self.loading = True
        self.title_text.configure(text='지적도 조회 중…')
        def worker():
            try:
                self.result.put(parcels.address_map(self.address,reach))
            except Exception as exc:
                from .preferences import safe_message
                self.result.put(safe_message(exc) if isinstance(exc,ValueError) else '필지 조회 실패 · 연결 또는 인증 설정을 확인하세요.')
        threading.Thread(target=worker,daemon=True).start()
        self.after(100,self.received,reach)

    def received(self,reach):
        try:
            result = self.result.get_nowait()
        except queue.Empty:
            self.after(100,self.received,reach)
            return
        self.loading = False
        if isinstance(result,str):
            self.title_text.configure(text=result)
            self.expand.configure(text='다시 조회',state='normal',command=lambda:self.fetch(reach))
            return
        location,lots,keys = result
        self.x,self.y,label = location
        self.selected = (self.selected & lots.keys()) if self.lots else set(keys)
        self.lots = lots
        self.keys = list(lots)
        self.tree = STRtree([lots[k][1] for k in self.keys])
        self.reach,self.scale = reach, 190/reach
        self.title_text.configure(text=f'{label}   ·   주변 {len(lots):,}필지')
        self.expand.configure(text='주변 더 보기',command=self.widen,state='normal' if reach<600 else 'disabled')
        self.canvas.scan_mark(0,0)
        self.canvas.scan_dragto(round(self.canvas.canvasx(0)),round(self.canvas.canvasy(0)),gain=1)
        self.redraw()

    def widen(self):
        self.fetch(min(600,self.reach*2))

    def world(self,e):
        c = self.canvas
        return Point(self.x+(c.canvasx(e.x)-c.winfo_width()/2)/self.scale,
                     self.y-(c.canvasy(e.y)-c.winfo_height()/2)/self.scale)

    def hit(self,e):
        if self.lots and not self.loading:
            point = self.world(e)
            if abs(point.x-self.x)>self.reach or abs(point.y-self.y)>self.reach:
                return None
            hits = self.tree.query(point,predicate='within')
            if len(hits)==1:
                return self.keys[hits[0]]

    def hover(self,e):
        k = self.hit(e)
        if k:
            p,g = self.lots[k]
            self.hint.configure(text=f"{p['addr']}   ·   {p['JIBUN']}   ·   {g.area:,.1f}㎡   ·   클릭으로 추가·해제")
        else:
            self.hint.configure(text='클릭으로 필지 추가·해제   /   휠로 확대·축소   /   오른쪽 드래그로 이동')

    def choose(self,e):
        key = self.hit(e)
        if key:
            self.selected.symmetric_difference_update([key])
            self.redraw()

    def zoom(self,e):
        if self.lots:
            pivot = self.world(e)
            prev = self.scale
            self.scale = min(25,max(80/self.reach,prev*(1.35 if e.delta>0 else 1/1.35)))
            c = self.canvas
            c.scan_mark(0,0)
            c.scan_dragto(round((self.x-pivot.x)*(self.scale-prev)),round((pivot.y-self.y)*(self.scale-prev)),gain=1)
            self.redraw()
        return 'break'

    def redraw(self,event=None):
        if not self.lots:
            return
        c = self.canvas
        c.delete('all')
        def xy(x,y):
            return (c.winfo_width()/2+(x-self.x)*self.scale,c.winfo_height()/2-(y-self.y)*self.scale)
        frame = box(self.x-self.reach,self.y-self.reach,self.x+self.reach,self.y+self.reach)
        labels = []
        for key,(p,g) in self.lots.items():
            active = key in self.selected
            fill = '#8cdec2' if active else ('#d4e1e4' if (p['JIBUN'] or '').strip().endswith('도') else PAPER)
            for poly in get_parts(g if frame.covers(g) else g.intersection(frame)):
                if poly.geom_type!='Polygon' or poly.area<.01:
                    continue
                for i,ring in enumerate([poly.exterior,*poly.interiors]):
                    c.create_polygon([xy(x,y) for x,y in ring.coords],fill=fill if not i else BASE,
                                     outline=ACCENT if active else '#99b1b8',width=2 if active else 1)
                if active or poly.area*self.scale**2>1150:
                    pos = poly.representative_point()
                    labels.append((xy(pos.x,pos.y),p['JIBUN']))
        for pos,label in labels:
            c.create_text(*pos,text=label,fill='#1b3944',font=('맑은 고딕',-12))
        a,b = xy(self.x,self.y)
        c.create_oval(a-3,b-3,a+3,b+3,fill='#d73f25',outline='white')
        self.update_info()

    def update_info(self,*_):
        self.go.configure(state='disabled')
        self.canvas.delete('radius')
        if not self.selected:
            self.summary.configure(text='지도에서 사업대지로 쓸 필지를 선택하세요. 빨간 점은 주소 위치입니다.')
            return
        radius = self.radius.get().strip()
        if not radius.isdecimal() or len(radius)>4 or not 1<=int(radius)<=MAX_RADIUS:
            self.summary.configure(text=f'반경은 1~{MAX_RADIUS}m 정수로 입력하세요.')
            return
        try:
            site,(x,y),_ = parcels.selection(self.lots,self.selected,int(radius))
        except ValueError as exc:
            self.summary.configure(text=str(exc))
            return
        c = self.canvas
        a,b = c.winfo_width()/2+(x-self.x)*self.scale,c.winfo_height()/2-(y-self.y)*self.scale
        r = self.scale*int(radius)
        c.create_oval(a-r,b-r,a+r,b+r,outline='#006ac5',dash=(5,4),width=2,tags='radius')
        names = [self.lots[k][0]['JIBUN'] for k in sorted(self.selected)]
        self.summary.configure(text=f"선택 {len(names)}필지   ·   {site.area:,.2f}㎡   ·   {', '.join(names[:8])}"+(' 외' if len(names)>8 else ''))
        if not self.loading:
            self.go.configure(state='normal')

    def start(self):
        from .app import building_glb_args, rhino_args, save_memo

        app = self.app
        name = self.name.get().strip(' .')
        if not name or re.search(r'[\\/:*?"<>|]',name) or (self.works/name).exists():
            messagebox.showwarning('새 작업','사용할 수 있는 새 작업 이름을 입력하세요.',parent=self)
            return
        radius = self.radius.get().strip()
        site,_,_ = parcels.selection(self.lots,self.selected,int(radius))
        args = ['model','--worksdir',str(self.works),'--pick',name,'--radius',radius,'--parcel-center',
                str(self.x),str(self.y),str(self.reach),'--pnus',','.join(sorted(self.selected)),
                '--parcel-hash',parcels.digest(site),'--off',','.join(app.elements_off())]
        if not app.ramps3d.get():
            args.append('--no-ramps')
        if app.flat3d.get():
            args.append('--flat')
        elif app.regional.get():
            args.append('--regional')
        args.append('--photo' if app.photo3d.get() else '--plain')
        output = rhino_args(app)
        only = '--rhino-only' in output
        if hasattr(app,'detail_mode'):
            from .site3d.cost_display import DETAIL_MODES
            mode = next((key for key,label in DETAIL_MODES.items() if label == app.detail_mode.get()), 'balanced')
            args.extend(['--detail-mode','full' if only else mode])
        if not only and hasattr(app,'fast_view'):
            args.append('--fast-view' if app.fast_view.get() else '--no-fast-view')
        from .actual_ui import arguments
        args.extend(arguments(app))
        args.extend(building_glb_args(app))
        args.extend(output)
        selected_rules = [key for key,var in getattr(self,'auto_rule_vars',{}).items() if var.get()]
        if selected_rules:
            args.extend(['--auto-rules',','.join(selected_rules)])
        if app.run(args,'지적도와 대지 모델 생성 중…'):
            app.new_pick = name
            app.pending = (name,int(radius))
            app.radius3d.set(radius)
            app.shape3d.set('원형 반경(m)')
            save_memo(name,addr=self.address)
            self.destroy()
