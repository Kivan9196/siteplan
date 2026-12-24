"""Local city detail controls. Source photos and filenames never enter preferences."""
import json
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from .workspace_ui import ACCENT, FONT


def reset(app):
    app.city_assets=None
    app.city_info.set('수목·건물 거리별 표현과 교량 연결 검사')


def select(app, path):
    from .site3d.city_detail import parse
    cfg=parse(path)
    counts=[len(cfg.get(k,[])) for k in ('landmarks','facades','bridges')]
    app.city_enabled.set(True)
    app.city_assets=str(Path(path).resolve())
    if counts[1]:
        app.scene_mode.set('projection')
    app.city_info.set(f'형상 {counts[0]} · 사진 {counts[1]} · 교량 {counts[2]}')


def choose(app):
    p=filedialog.askopenfilename(parent=app,title='도시 상세 자료 선택',filetypes=[('도시 상세 JSON','*.json')])
    if p:
        try:
            select(app,p)
        except (OSError,ValueError) as exc:
            messagebox.showerror('도시 상세',str(exc),parent=app)


def arguments(app):
    if not hasattr(app,'city_enabled'):
        return []
    if not app.city_enabled.get():
        return ['--no-city-detail']
    return ['--city-detail']+(['--city-assets',app.city_assets] if app.city_assets else [])


def controls(frame,app):
    row=ttk.Frame(frame)
    row.grid(row=3,column=0,sticky='ew',pady=(6,0))
    app.city_enabled=tk.BooleanVar(master=app,value=True)
    app.city_info=tk.StringVar(master=app)
    reset(app)
    ttk.Checkbutton(row,text='도시 상세',variable=app.city_enabled).pack(side='left',padx=(0,16))
    for label,action in [('건물 지정',lambda:open_editor(app)),('자료 선택',lambda:choose(app)),
                         ('해제',lambda:reset(app))]:
        ttk.Button(row,text=label,command=action,cursor='hand2',style='Soft.TButton').pack(side='left',padx=2)
    ttk.Label(row,textvariable=app.city_info,style='Help.TLabel',wraplength=224).pack(side='left',padx=8)


def open_editor(app):
    p=filedialog.askopenfilename(parent=app,title='건물을 찾을 기존 결과의 model.json 선택',
                                 filetypes=[('모델 자료','model.json')])
    if not p:
        return
    try:
        path=Path(p)
        if path.name!='model.json' or path.stat().st_size>512*1024**2:
            raise ValueError()
        data=json.loads(path.read_bytes())
        if not isinstance(data,dict) or not isinstance(data.get('buildings'),list) or not data.get('nodes'):
            raise ValueError()
        Editor(app,data)
    except (OSError,KeyError,ValueError,TypeError,IndexError):
        messagebox.showerror('건물 지정','기존 결과의 지형이 포함된 model.json을 선택하세요.',parent=app)


class Editor(tk.Toplevel):
    def __init__(self,app,data):
        from .site3d import city_detail, facade
        labels={r['id']:' · '.join(r['reason']) for r in city_detail.identify(data)}
        rows=[(b,reason,labels.get(fid,'')) for fid,b,i,reason in facade._registry(data)]
        self.rows=sorted(rows,key=lambda r:(bool(r[1]),not bool(r[2]),-r[0]['height']))
        super().__init__(app)
        self.title('건물 지정  |  외벽·지붕·랜드마크')
        self.geometry(f'{min(920,self.winfo_screenwidth()-46)}x{min(654,self.winfo_screenheight()-90)}')
        self.transient(app.winfo_toplevel())
        self.app=app
        self.data=data
        self.pending=[]
        self.current=None
        self.selected=None
        self.edges=[]
        self.grid_columnconfigure(0,weight=1)
        self.grid_rowconfigure(1,weight=1)
        top=tk.Frame(self,bg='#10383f',padx=18,pady=12)
        top.grid(row=0,column=0,sticky='ew')
        tk.Label(top,text='건물에 상세 자료 연결',font=(FONT,-20,'bold'),fg='white',bg='#10383f').pack(anchor='w')
        tk.Label(top,text='목록에서 건물을 고른 뒤 도면에서 외벽을 누르세요. 위쪽이 북쪽입니다.',
                 font=(FONT,-13),fg='#cde9e0',bg='#10383f').pack(anchor='w',pady=(3,0))
        box=ttk.Frame(self,padding=12)
        box.grid(row=1,column=0,sticky='nsew')
        box.columnconfigure(1,weight=1)
        box.rowconfigure(1,weight=1)
        bar=ttk.Frame(box)
        bar.grid(row=0,column=0,sticky='ew',padx=(0,12),pady=(0,6))
        ttk.Label(bar,text='이름·ID').pack(side='left')
        self.search=tk.StringVar(self)
        ttk.Entry(bar,textvariable=self.search,width=26).pack(side='left',padx=7,expand=True,fill='x')
        left=ttk.Frame(box)
        left.grid(row=1,column=0,sticky='nsew',padx=(0,12))
        self.table=ttk.Treeview(left,show='headings',columns=('name','height'),height=6,selectmode='browse')
        self.table.heading('name',text='건물 · 검토 후보 우선')
        self.table.heading('height',text='높이 m')
        self.table.column('name',width=192)
        self.table.column('height',width=64,anchor='e')
        scroll=ttk.Scrollbar(left,command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.table.pack(side='left',fill='both',expand=True)
        self.table.tag_configure('held',foreground='#869498')
        self.table.bind('<<TreeviewSelect>>',self.choose_row)
        self.heading=ttk.Label(box,text='',style='Note.TLabel')
        self.heading.grid(row=0,column=1,sticky='w')
        self.map=tk.Canvas(box,bg='#f2f7f6',highlightthickness=0,width=310,height=142)
        self.map.grid(row=1,column=1,sticky='nsew')
        self.map.bind('<Configure>',self.redraw)
        self.map.bind('<Button-1>',self.pick)
        self.status=ttk.Label(box,text='',wraplength=610)
        self.status.grid(row=2,column=0,columnspan=2,sticky='w',pady=6)
        self.search.trace_add('write',self.refresh)
        self.refresh()
        buttons=ttk.Frame(box)
        buttons.grid(row=3,column=0,columnspan=2,sticky='w')
        for text,action in [('외벽 사진',lambda:self.asset('edge')),('지붕 사진',lambda:self.asset('roof')),
                            ('랜드마크 OBJ',lambda:self.asset('building')),('옥상 OBJ',lambda:self.asset('top')),
                            ('지붕 치수',self.dimensions),('토목 OBJ',lambda:self.asset('infrastructure'))]:
            ttk.Button(buttons,text=text,command=action,style='Soft.TButton').pack(side='left',padx=(0,4))
        self.summary=ttk.Label(box,text='',wraplength=634,style='Help.TLabel')
        self.summary.grid(row=4,column=0,columnspan=2,sticky='w',pady=6)
        self.describe()
        bottom=ttk.Frame(box)
        bottom.grid(row=5,column=0,columnspan=2,sticky='ew')
        ttk.Button(bottom,text='자료 저장 후 선택',command=self.save,style='Soft.TButton').pack(side='right')
        ttk.Button(bottom,text='마지막 지정 취소',command=self.undo).pack(side='right',padx=6)
        ttk.Button(bottom,text='ID 복사',command=self.copy_id).pack(side='left')

    def refresh(self,*_):
        self.table.delete(*self.table.get_children())
        self.current=None
        self.selected=None
        query=self.search.get().strip().lower()
        for i,(b,why,candidate) in enumerate(self.rows):
            if query and query not in (str(b['name'])+' '+str(b['id'])+' '+candidate).lower():
                continue
            self.table.insert('','end',iid=str(i),values=(('◆ ' if candidate else '')+str(b['name']),f"{b['height']:.1f}"),
                              tags=('held',) if why else ())
        if self.table.get_children():
            self.table.selection_set(self.table.get_children()[0])
            self.choose_row()
        else:
            self.heading.config(text='검색 결과 없음')
            self.status.config(text='')
            self.map.delete('all')

    def choose_row(self,*_):
        if self.table.selection():
            self.current=self.rows[int(self.table.selection()[0])]
            self.selected=None
            self.redraw()

    def redraw(self,*_):
        c=self.map
        c.delete('all')
        if self.current is None:
            return
        b,why,label=self.current
        self.heading.config(text=f"{b['id']}   {label}")
        w,h=c.winfo_width(),c.winfo_height()
        x,y=zip(*b['loops'][0])
        scale=max(1,min(w-64,h-58))/max(max(x)-min(x),max(y)-min(y),.01)
        def xy(p):
            return (w/2+(p[0]-(min(x)+max(x))/2)*scale,h/2-(p[1]-(min(y)+max(y))/2)*scale)
        c.create_text(w-20,22,text='↑ N',fill=ACCENT)
        for i,loop in enumerate(b['loops']):
            c.create_polygon([xy(p) for p in loop],fill='#dcece6' if i==0 else '#f2f7f6',outline='#367f77')
        pts=[xy(p) for p in b['loops'][0]]
        self.edges=list(zip(pts,pts[1:]+pts[:1]))
        for i,(a,bp) in enumerate(self.edges):
            focus=i==self.selected
            c.create_line(*a,*bp,width=5 if focus else 2,fill='#dd682f' if focus else ACCENT)
            if focus or (len(pts)<40 and math.dist(a,bp)>24):
                c.create_text((a[0]+bp[0])/2,(a[1]+bp[1])/2-10,text=str(i),fill='#862b10' if focus else '#193c41')
        note=why or '주황색으로 표시할 외벽을 클릭하세요. 사진은 외부에서 바라본 방향으로 연결됩니다.'
        if not why and self.selected is not None:
            note=f"외벽 {self.selected}번 · 폭 {math.dist(*self.edges[self.selected])/scale:.2f} m · 건물 높이 {b['height']:.2f} m"
        self.status.config(text=note)

    def pick(self,e):
        if not self.current or not self.edges:
            return
        def distance(pair):
            (x,y),(u,v)=pair
            dx,dy=u-x,v-y
            t=max(0,min(1,((e.x-x)*dx+(e.y-y)*dy)/max(dx*dx+dy*dy,1e-9)))
            return math.hypot(x+t*dx-e.x,y+t*dy-e.y)
        index=min(range(len(self.edges)),key=lambda i:distance(self.edges[i]))
        self.selected=index if distance(self.edges[index])<=18 else None
        self.redraw()

    def copy_id(self):
        if self.current:
            self.clipboard_clear()
            self.clipboard_append(self.current[0]['id'])

    def check(self):
        if not self.current or self.current[1]:
            messagebox.showinfo('대상 확인',self.current[1] if self.current else '건물을 고르세요.',parent=self)
            return False
        return True

    def asset(self,kind):
        if kind!='infrastructure' and not self.check():
            return
        if kind=='edge' and self.selected is None:
            messagebox.showinfo('외벽 선택','먼저 도면에서 외벽에 해당하는 선을 클릭하세요.',parent=self)
            return
        photo=kind in ('edge','roof')
        pick=filedialog.askopenfilename(parent=self,title='사용 권한이 있는 자료 선택',
                 filetypes=[('사진','*.png *.jpg *.jpeg') if photo else ('OBJ 형상','*.obj')])
        if not pick:
            return
        source=simpledialog.askstring('출처','권한이 있는 원본의 출처 또는 도면 번호',parent=self)
        if not source:
            return
        item={} if kind=='infrastructure' else dict(buildingId=self.current[0]['id'])
        if kind=='infrastructure':
            prompt=('기존 상판과 겹치지 않는 주탑·케이블 등의 원점과 각도를 입력하세요.\n'
                    'EPSG:5186 동쪽 X, 북쪽 Y, 절대 표고 EL(m), 반시계 회전각(°) 순서입니다.\n'
                    '네 숫자를 공백으로 구분하세요. OBJ 축은 동·북·위, 단위는 m입니다.')
            value=simpledialog.askstring('구조물 기준 좌표',prompt,parent=self)
            if not value:
                return
            try:
                x,y,z,angle=map(float,value.split())
                if not all(map(math.isfinite,(x,y,z,angle))):
                    raise ValueError()
            except ValueError:
                messagebox.showerror('좌표 확인','네 숫자를 공백으로 구분해 주세요.',parent=self)
                return
            item.update(kind=kind,origin=[x,y,z],angle=angle,file=Path(pick).name,source=source)
        elif photo:
            item.update(image=Path(pick).name,credit=source)
            if kind=='edge':
                item['edge']=self.selected
            else:
                item['roof']=True
        else:
            angle=simpledialog.askfloat('OBJ 회전','동·북·상향, m 단위, 바닥 중앙 원점. 반시계 회전각(°)',initialvalue=0,parent=self)
            if angle is None:
                return
            item.update(kind='building' if kind=='building' else 'roof',file=Path(pick).name,angle=angle,source=source)
        self.pending.append(('facades' if photo else 'landmarks',item,Path(pick)))
        self.describe()

    def dimensions(self):
        if not self.check():
            return
        answer=simpledialog.askstring('지붕 상세','실제 치수를 공백으로 나누어 입력하세요 (m).\n박공 높이 용마루각도(°)\n옥탑 높이 폭 길이 동쪽이동 북쪽이동 회전각(°)\n파라펫 높이 두께',parent=self)
        if not answer:
            return
        try:
            name,*nums=answer.split()
            shape,keys={'박공':('gable',2),'옥탑':('box',6),'파라펫':('parapet',2)}[name]
            values=list(map(float,nums))
            if len(values)!=keys or not all(map(math.isfinite,values)):
                raise ValueError()
        except (KeyError,ValueError):
            messagebox.showerror('입력 확인','종류와 숫자 개수를 확인하세요.',parent=self)
            return
        source=simpledialog.askstring('출처','치수를 확인한 자료의 출처 또는 도면 번호',parent=self)
        if not source:
            return
        row=dict(kind='roof',shape=shape,height=values[0],source=source,buildingId=self.current[0]['id'])
        if shape=='box':
            row.update(size=values[1:3],offset=values[3:5],angle=values[5])
        else:
            row['angle' if shape=='gable' else 'width']=values[1]
        self.pending.append(('landmarks',row,None))
        self.describe()

    def describe(self):
        msg='사용할 OBJ와 사진은 한 폴더에 모아 두세요. 사진은 영상 투영으로 전환됩니다.'
        if self.pending:
            item=self.pending[-1][1]
            msg=f"총 {len(self.pending)}개 · 마지막 지정 {item.get('buildingId','토목 구조물')} · "+str(item.get('file') or item.get('image') or item['shape'])
        self.summary.config(text=msg)

    def undo(self):
        if self.pending:
            self.pending.pop()
            self.describe()

    def save(self):
        if not self.pending:
            messagebox.showinfo('자료 확인','연결할 자료를 먼저 지정하세요.',parent=self)
            return
        folders={f.parent.resolve() for _,_,f in self.pending if f}
        if len(folders)>1:
            messagebox.showinfo('저장 위치','사진과 OBJ를 한 폴더에 모은 뒤 다시 지정하세요.',parent=self)
            return
        folder=next(iter(folders),Path.home()/'Documents')
        path=filedialog.asksaveasfilename(parent=self,title='원본 자료와 같은 폴더에 새 JSON 저장',initialdir=folder,
                initialfile='도시상세.json',defaultextension='.json',filetypes=[('도시 상세 JSON','*.json')])
        if not path:
            return
        path=Path(path)
        if path.exists() or (folders and path.parent.resolve() not in folders):
            messagebox.showerror('저장 위치','자료와 같은 폴더에 새 이름으로 저장하세요.',parent=self)
            return
        cfg={'version':1,'landmarks':[],'facades':[]}
        for key,row,_ in self.pending:
            cfg[key].append(row)
        try:
            from .site3d import facade, landmarks
            data=dict(self.data,scene_mode='projection',buildings=[dict(r) for r in self.data['buildings']])
            landmarks.prepare(data,cfg['landmarks'],path.parent)
            facade.prepare(path.parent,data,cfg['facades'],path.parent)
            with path.open('x',encoding='utf8') as f:
                json.dump(cfg,f,ensure_ascii=False,indent=2,allow_nan=False)
            select(self.app,path)
        except (ValueError,OSError,TypeError) as exc:
            messagebox.showerror('저장 보류',str(exc),parent=self)
            return
        self.destroy()
