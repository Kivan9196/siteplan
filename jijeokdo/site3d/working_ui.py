"""Choose whole 200 m context tiles around the permanent 150 m core."""
import tkinter as tk
from tkinter import ttk
import os
from .study import row,choice,note,action
from . import working_set as ws


class WorkingTab:
    def __init__(self,owner):
        self.owner=owner
        page=owner.tab('경량 작업본')
        r=row(page)
        self.mode=choice(r,'범위',['전체 · 원경 간소화','핵심 + 선택 구역'],20)
        self.formats=choice(r,'저장',['3DM','SKP','3DM + SKP'],12)
        action(r,'작업본 만들기',self.launch)
        self.reuse=tk.BooleanVar(page,True)
        ttk.Checkbutton(r,text='동일 결과 재사용',variable=self.reuse).pack(side='left')
        note(page,'대지 150m 이내와 보호 구간, 지형·도로·보도는 유지합니다. 그 밖의 건물과 반복 시설은 200m 구역 단위로 선택하세요.')
        note(page,'구역은 건물 중심과 시설 위치를 기준으로 합니다. 구역에 걸친 건물도 통째로 남기며, 먼 가로등과 수목은 단순한 공유 입체로 바꿉니다.')
        self.counts=ws.tiles(owner.data)
        self.chosen=set()
        self.map=c=tk.Canvas(page,background='#F2F6F8',highlightthickness=0)
        c.pack(fill='both',expand=True,pady=4)
        c.bind('<Configure>',self.draw)
        c.bind('<Button-1>',self.toggle)
        self.mode.bind('<<ComboboxSelected>>',self.draw)
        self.info=tk.StringVar(page,value='')
        ttk.Label(page,textvariable=self.info).pack(anchor='w')
        note(page,'화면 밖 숨김은 SketchUp의 자료 신뢰도 메뉴에서 실행 후 복원합니다. Rhino 보정 창에서는 시점 이동에 따라 갱신됩니다.')
        self.draw()

    def draw(self,event=None):
        c=self.map
        c.delete('all')
        if not self.counts:
            return
        radius=max(max(abs(x+.5),abs(y+.5)) for x,y in self.counts)+.7
        self.ox=c.winfo_width()/2
        self.oy=c.winfo_height()/2
        self.unit=max(1,min(self.ox,self.oy)/radius)
        full=self.mode.current()==0
        for (i,j),num in self.counts.items():
            x,y=self.ox+i*self.unit,self.oy-(j+1)*self.unit
            selected=full or (i,j) in self.chosen
            c.create_rectangle(x+1,y+1,x+self.unit-1,y+self.unit-1,outline='',fill='#B2DAD1' if selected else '#D9E2E7')
            if self.unit>28:
                c.create_text(x+self.unit/2,y+self.unit/2,text=str(num),fill='#214A4D')
        for ring in self.owner.data['site']:
            c.create_polygon([(self.ox+x*self.unit/ws.SIZE,self.oy-y*self.unit/ws.SIZE) for x,y,*_ in ring],fill='#B75127',outline='white')
        self.info.set(f"선택 {len(self.counts) if full else len(self.chosen)} / {len(self.counts)}구역   ·   숫자는 전체 건물과 시설 수입니다. 클릭해서 필요한 구역을 선택하세요.")

    def toggle(self,event):
        if not self.counts:
            return
        key=ws.tile([(event.x-self.ox)*ws.SIZE/self.unit,(self.oy-event.y)*ws.SIZE/self.unit])
        if key in self.counts:
            self.mode.current(1)
            self.chosen.symmetric_difference_update({key})
            self.draw()

    def launch(self):
        selection=None if self.mode.current()==0 else sorted(self.chosen)
        formats=[('3dm',),('skp',),('skp','3dm')][self.formats.current()]
        reuse=self.reuse.get()
        def done(result):
            folder,r,cached=result
            sizes='   '.join(f'{k} {after/1e6:.2f} MB'+(f' ({100*(after/before-1):+.2f}%)' if before else '') for k,(before,after) in r['sizes'].items())
            self.owner.status.set(('재사용' if cached else '저장')+f"   ·   건물 {r['buildings'][0]} → {r['buildings'][1]}   ·   시설 {r['placements'][0]} → {r['placements'][1]}   ·   원경 간소화 {r['far']}   ·   {sizes}")
            os.startfile(str(folder))
        self.owner.launch(lambda:ws.generate(self.owner.folder,formats,selection,reuse),done)
