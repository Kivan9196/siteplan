"""Isolated desktop workspace for immutable saved site snapshots."""
import json
import os
import tkinter as tk
import threading
from datetime import datetime
from pathlib import Path
from queue import SimpleQueue
from tkinter import ttk, messagebox
from . import alternatives as alt, auto_history as history


def row(parent):
    r=ttk.Frame(parent)
    r.pack(fill='x',pady=4)
    return r


def label(parent,text):
    ttk.Label(parent,text=text).pack(side='left',padx=(0,6))


def field(parent,title,initial='',width=8):
    label(parent,title)
    v=tk.StringVar(parent,value=str(initial))
    ttk.Entry(parent,textvariable=v,width=width).pack(side='left',padx=(0,12))
    return v


def choice(parent,title,items,width=16):
    label(parent,title)
    box=ttk.Combobox(parent,values=list(items),state='readonly',width=width)
    box.current(0)
    box.pack(side='left',padx=(0,12))
    return box


def action(parent,title,cmd):
    b=ttk.Button(parent,text=title,command=cmd,cursor='hand2')
    b.pack(side='left',padx=(0,6))
    return b


def note(parent,text):
    ttk.Label(parent,text=text,foreground='#48617A',wraplength=900).pack(anchor='w',pady=3)


class Study:
    def __init__(self,window,source):
        self.w=window
        style=ttk.Style(window)
        style.configure('.',font=('맑은 고딕',9),background='#F5F8FA',foreground='#223E4B')
        style.configure('TButton',background='#DFEEED',padding=(6,4),borderwidth=1)
        style.map('TButton',background=[('active','#C4E1DE')],foreground=[('disabled','#95A5AD')])
        style.configure('TNotebook.Tab',padding=(10,6),background='#E3EBEF')
        style.map('TNotebook.Tab',background=[('selected','#16675F')],foreground=[('selected','#FFFFFF')])
        style.configure('Treeview',rowheight=23,fieldbackground='white',background='white')
        style.configure('Treeview.Heading',background='#DFEBEF',padding=3)
        style.map('Treeview',background=[('selected','#16675F')],foreground=[('selected','white')])
        self.source=Path(source).resolve()
        self.folder=self.source.parent
        self.digest=history.file_hash(self.source)
        self.data=json.loads(self.source.read_bytes())
        self.ensure_current()
        self.result=None
        self.busy=False
        self.status=tk.StringVar(window,value='저장한 model.json을 기준으로 합니다. 작업 결과는 별도 폴더에 저장됩니다.')
        window.title('지적도 및 대지 생성  |  대지 검토')
        window.geometry('%dx%d'%(min(1100,window.winfo_screenwidth()-40),min(795,window.winfo_screenheight()-75)))
        window.minsize(790,570)
        window.protocol('WM_DELETE_WINDOW',self.close)
        bar=tk.Frame(window,bg='#183C4C')
        bar.pack(fill='x')
        tk.Label(bar,text='지적도 및 대지 생성  |  대지 검토',font=('맑은 고딕',13,'bold'),fg='white',bg='#183C4C').pack(side='left',padx=18,pady=10)
        d=self.data
        for suffix,caption in (('.3dm','Rhino 보정'),('.skp','SketchUp 열기')):
            if (self.folder/('대지모델'+suffix)).is_file():
                ttk.Button(bar,text=caption,command=lambda ext=suffix:self.open_native(ext)).pack(side='right',padx=5)
        tk.Label(bar,text=f"{str(d.get('address',''))[:40]}   ·   {d.get('siteArea',0):,.1f} ㎡   ·   {self.folder.name}",
                 fg='#DDEDE9',bg='#183C4C').pack(side='right',padx=18)
        ttk.Label(window,textvariable=self.status,wraplength=900,padding=(14,6),foreground='#126556').pack(side='bottom',fill='x')
        self.book=ttk.Notebook(window)
        self.book.pack(fill='both',expand=True,padx=12,pady=(10,0))
        self.level=tk.StringVar(window)
        self.grade_tab()
        from .section_ui import SectionTab
        self.sections=SectionTab(self)
        from .refresh_ui import Revisions
        self.revisions=Revisions(self)
        from .working_ui import WorkingTab
        self.work=WorkingTab(self)

    def open_native(self,ext):
        def work():
            if ext=='.3dm':
                from .rhino_session import open_panel
                open_panel(self.source)
            else:
                from . import run
                spec=json.loads((self.folder/'input.json').read_bytes())
                run._open_live(run._application()[0],self.folder,self.folder/'대지모델.skp',spec,spec.get('fastView',True))
            return '선택한 모델을 여는 중입니다.'
        self.launch(work,self.status.set)

    def ensure_current(self):
        if history.file_hash(self.source)!=self.digest:
            raise ValueError('원본이 변경되었습니다. 창을 닫고 새로 여세요.')

    def tab(self,title):
        body=ttk.Frame(self.book,padding=10)
        self.book.add(body,text='  '+title+'  ')
        return body

    def close(self):
        if self.busy:
            self.status.set('작업이 끝난 뒤 닫으세요.')
        else:
            self.w.destroy()

    def launch(self,work,done=None):
        if self.busy:
            return
        self.busy=True
        self.status.set('계산하고 있습니다. 원본을 수정하지 마세요.')
        q=SimpleQueue()
        def worker():
            try:
                self.ensure_current()
                out=work()
                self.ensure_current()
                q.put((out,None))
            except Exception as exc:
                q.put((None,str(exc) or type(exc).__name__))
        def poll():
            if q.empty():
                self.w.after(100,poll)
                return
            out,error=q.get()
            self.busy=False
            if error:
                self.status.set('작업 중단 · '+error)
                messagebox.showerror('대지 검토',error,parent=self.w)
            elif done:
                done(out)
            else:
                self.status.set('저장 완료 · '+str(out))
                os.startfile(str(out if out.is_dir() else out.parent))
        threading.Thread(target=worker,daemon=True).start()
        self.w.after(100,poll)

    def dest(self,title):
        folder=self.folder/'대지검토'/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_'+title)
        folder.mkdir(parents=True)
        return folder

    def grade_tab(self):
        page=self.tab('계획고 비교')
        if self.data.get('flat') or self.data.get('regional') or not self.data.get('grading',{}).get('inside'):
            note(page,'계획고 비교에는 정밀 지형이 필요합니다. 평지와 광역 지형에서는 수량과 추천을 생략합니다.')
            return
        r=row(page)
        self.center=field(r,'중심 EL(m)')
        self.step=field(r,'간격(m)','0.10',6)
        self.count=field(r,'±단계','5',4)
        self.priority=choice(r,'추천 기준',alt.TITLES.values(),14)
        action(r,'다시 비교',self.compare)
        r=row(page)
        self.rates=[field(r,title,width=10) for title in ('절토 원/㎥','성토 원/㎥','옹벽 원/㎡')]
        self.run=field(r,'보행 수평거리(m)')
        r=row(page)
        self.inputs=[]
        for name,edges in zip(('차량','보행'),alt.entrances(self.data)):
            options=[f'#{i} {e[6]}  X{(e[0]+e[2])/2:.1f} Y{(e[1]+e[3])/2:.1f}' for i,e in edges]
            box=choice(r,name,['자동 · 원점 근처' if edges else '접도 정보 없음',*options],30)
            self.inputs.append((box,[None]+[i for i,e in edges]))
        self.advice=tk.StringVar(self.w)
        ttk.Label(page,textvariable=self.advice,foreground='#006B58',wraplength=850).pack(anchor='w',pady=6)
        grid=ttk.Frame(page)
        grid.pack(fill='both',expand=True)
        self.table=t=ttk.Treeview(grid,columns=list(alt.COLUMNS),show='headings',height=9,selectmode='browse')
        scroll=ttk.Scrollbar(grid,command=t.yview)
        t.configure(yscrollcommand=scroll.set)
        horizontal=ttk.Scrollbar(grid,orient='horizontal',command=t.xview)
        t.configure(xscrollcommand=horizontal.set)
        horizontal.pack(side='bottom',fill='x')
        scroll.pack(side='right',fill='y')
        t.pack(fill='both',expand=True)
        t.tag_configure('best',background='#CDF1E7')
        for k,heading in alt.COLUMNS.items():
            t.heading(k,text=heading)
            t.column(k,width=110 if k=='cost' else 88,minwidth=84,anchor='center')
        t.bind('<<TreeviewSelect>>',self.select)
        r=row(page)
        label(r,'선택 EL')
        ttk.Label(r,textvariable=self.level,width=10).pack(side='left')
        action(r,'SketchUp용 EL 복사',self.copy_grade)
        action(r,'계획 3DM 사본',self.save_rhino)
        action(r,'비교표 저장',self.save_grade)
        for text in alt.NOTES:
            note(page,text)
        self.compare()
        def dirty(*_):
            if self.result:
                self.result=None
                self.table.delete(*self.table.get_children())
                self.level.set('')
                self.advice.set('조건이 바뀌었습니다. 다시 비교를 눌러 주세요.')
        for value in [self.center,self.step,self.count,*self.rates,self.run]:
            value.trace_add('write',dirty)
        for box in [self.priority,*[x[0] for x in self.inputs]]:
            box.bind('<<ComboboxSelected>>',dirty)

    def select(self,event=None):
        sel=self.table.selection()
        if self.result and sel:
            self.level.set(f"{self.result['rows'][int(sel[0])]['level']:.3f}")

    def compare(self):
        self.table.delete(*self.table.get_children())
        self.result=None
        self.level.set('')
        try:
            vehicle,walk=[ids[box.current()] for box,ids in self.inputs]
            rates=[x.get().strip() for x in self.rates]
            a=alt.compare(self.data,center=self.center.get().strip() or None,step=self.step.get(),count=int(self.count.get()),
                          priority=list(alt.TITLES)[self.priority.current()],vehicle=vehicle,walk=walk,
                          run=self.run.get().strip() or None,rates=rates if any(rates) else None)
        except (ValueError,ArithmeticError) as exc:
            self.advice.set('계산 보류 · '+str(exc))
            return
        self.result=a
        for i,r in enumerate(a['rows']):
            best=r['level']==a['recommended']
            items=['—' if r[k] is None else format(r[k],',.0f' if k=='cost' else ',.3f' if k=='level' else ',.2f') for k in alt.COLUMNS]
            self.table.insert('','end',iid=str(i),values=items,tags=('best',) if best else ())
            if best:
                recommended=str(i)
        self.table.selection_set(recommended)
        self.table.see(recommended)
        self.select()
        detail='  ·  '.join(f"{s} #{a[k]} EL {a[k+'El']:.3f}" for k,s in [('vehicle','차량'),('walk','보행')] if a[k] is not None)
        self.advice.set(f"추천 EL {a['recommended']:.3f}  ·  {alt.TITLES[a['priority']]}  /  균형 EL {a['balanceEl']:.3f}  ·  {detail}")

    def copy_grade(self):
        if self.level.get():
            self.w.clipboard_clear()
            self.w.clipboard_append(self.level.get())
            self.status.set('SketchUp 계획고 창의 EL에 붙여 넣으세요. 수직 경계 기준입니다.')

    def save_grade(self):
        if self.result:
            result=self.result
            def work():
                target=self.dest('계획고')
                alt.save(result,target)
                return target
            self.launch(work)

    def save_rhino(self):
        from .rhino_session import _copy
        if self.level.get():
            level=float(self.level.get())
            self.launch(lambda:_copy(self.folder,level=level))


def open_study(source):
    root=tk.Tk()
    ttk.Style().theme_use('clam')
    Study(root,source)
    root.mainloop()
