"""Two-click section plan, using the stored model's local XY metres."""
import tkinter as tk
from tkinter import ttk
from . import sections
from .study import row,note,action,label


class SectionTab:
    def __init__(self,study):
        self.owner=study
        self.lines=[]
        self.start=None
        self.data=study.data
        page=study.tab('종횡단면')
        self.axes=sections.axes(self.data)
        self.defaults=tk.BooleanVar(page,True)
        self.planned=tk.BooleanVar(page,bool(study.level.get()))
        tools=row(page)
        ttk.Checkbutton(tools,text='중심 가로·세로',variable=self.defaults,command=self.draw).pack(side='left')
        ttk.Checkbutton(tools,text='계획고 사용',variable=self.planned).pack(side='left',padx=10)
        label(tools,'EL')
        ttk.Label(tools,textvariable=study.level,width=10).pack(side='left')
        action(tools,'한 단계 취소',self.undo)
        action(tools,'DXF + PDF 저장',self.save)
        note(page,'시작점과 끝점을 순서대로 클릭해 단면선을 추가하세요. 위쪽이 북쪽입니다. 계획고는 비교 표에서 행을 선택합니다.')
        self.canvas=c=tk.Canvas(page,background='#F5F8F8',highlightthickness=0)
        c.pack(fill='both',expand=True)
        self.status=tk.StringVar(page)
        ttk.Label(page,textvariable=self.status).pack(anchor='w')
        c.bind('<Button-1>',self.click)
        c.bind('<Configure>',lambda e:self.draw())
        self.draw()

    def xy(self,p):
        return (self.ox+self.scale*p[0],self.oy-self.scale*p[1])

    def draw(self):
        c=self.canvas
        c.delete('all')
        x0,x1=self.axes[0][1][0][0],self.axes[0][1][1][0]
        y0,y1=self.axes[1][1][0][1],self.axes[1][1][1][1]
        w,h=max(70,c.winfo_width()),max(70,c.winfo_height())
        self.scale=min((w-50)/(x1-x0),(h-50)/(y1-y0))
        self.ox=(w-self.scale*(x0+x1))/2
        self.oy=(h+self.scale*(y0+y1))/2
        for group,color in [(self.data.get('roadFootprint',[]),'#E4D6BF'),
                            ([b['loops'] for b in self.data.get('buildings',[])],'#B6CED6')]:
            for rings in group:
                for i,ring in enumerate(rings):
                    c.create_polygon([self.xy(p) for p in ring],fill=color if not i else '#F5F8F8',outline='white')
        for ring in self.data['site']:
            c.create_polygon([self.xy(p) for p in ring],fill='#71B6A7',outline='#17695B')
        lines=self.axes if self.defaults.get() else []
        for name,(a,b) in lines+[(f'C{i}',v) for i,v in enumerate(self.lines,1)]:
            color='#1B6788' if not name.startswith('C') else '#C25A32'
            c.create_line(*self.xy(a),*self.xy(b),fill=color,width=2,arrow='last')
            c.create_text(*self.xy(a),text=name,anchor='se',fill=color)
        if self.start is not None:
            x,y=self.xy(self.start)
            c.create_oval(x-4,y-4,x+4,y+4,fill='#DB5620')
        hint='끝점을 선택하세요.' if self.start else '시작점을 선택하세요.'
        self.status.set(f'임의 단면 {len(self.lines)}개   ·   {hint}   도로는 지표 기준, 건물은 기존 매스를 사용합니다.')

    def click(self,event):
        p=[(event.x-self.ox)/self.scale,(self.oy-event.y)/self.scale]
        if self.start is None:
            self.start=p
        elif self.start!=p:
            self.lines.append([self.start,p])
            self.start=None
        self.draw()

    def undo(self):
        if self.start:
            self.start=None
        elif self.lines:
            self.lines.pop()
        self.draw()

    def save(self):
        if self.start:
            self.status.set('두 번째 점을 선택하거나 한 단계 취소하세요.')
            return
        level=self.owner.level.get() if self.planned.get() else None
        if level=='':
            self.status.set('정밀 지형의 계획고를 선택하거나 계획고 사용을 해제하세요.')
            return
        lines=list(self.lines)
        defaults=self.defaults.get()
        self.owner.launch(lambda:sections.export(self.data,self.owner.dest('단면'),level,lines,defaults))
