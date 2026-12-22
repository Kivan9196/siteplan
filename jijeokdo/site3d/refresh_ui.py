"""Two-step partial refresh and optional native design carry-over."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from . import refresh, protect
from .study import action,row,field,note,choice


class Revisions:
    def __init__(self,owner):
        self.owner=owner
        self.preview=None
        self.last=None
        page=owner.tab('부분 갱신')
        r=row(page)
        self.mode=choice(r,'범위',refresh.MODES.values(),14)
        self.radius=field(r,'확대 반경(m)',owner.data.get('radius') or '')
        self.formats=choice(r,'저장',('3DM','SKP','3DM + SKP'),12)
        action(r,'① 새 자료 비교',self.fetch)
        r=row(page)
        self.ids=field(r,'추가 보호 건물 ID (쉼표 구분)',width=38)
        self.reuse=tk.BooleanVar(page,False)
        ttk.Checkbutton(r,text='1시간 이내 같은 조회 재사용',variable=self.reuse,command=self.invalidate).pack(side='left')
        note(page,'대지 안 건물과 별도 높이 자료는 보호합니다. 도로는 지형·수계가 맞을 때만 연결 요소를 함께 갱신합니다.')
        note(page,'원본은 변경하지 않습니다. 누락 건물은 유지하며, 반경 확대는 안쪽 건물과 등록 시설의 기존 위치를 우선합니다.')
        self.text=tk.Text(page,height=9,background='#EFF6F6',foreground='#173948',relief='flat',padx=12,pady=10)
        self.text.pack(fill='both',expand=True,pady=6)
        self.show('새 자료 비교를 누르면 변경될 건물 ID와 수량을 먼저 확인할 수 있습니다.')
        r=row(page)
        self.apply=action(r,'② 비교한 안 저장',self.commit)
        self.undo=action(r,'원본 사본 복구',self.restore)
        self.protect=action(r,'③ 보호 설계 합치기',self.merge)
        action(r,'기존 비교 불러오기',self.load)
        note(page,'③은 선택입니다. ②의 결과에는 수동 편집이 포함되지 않습니다. 같은 원점의 설계 파일에서 보호할 항목에 보호_ 접두어를 붙이세요.')
        note(page,'SKP는 최상위 객체·주변 건물의 이름 또는 태그, 3DM은 객체 이름 또는 레이어입니다. Rhino는 일반 형상을 옮기며 블록·주석·그룹·재질은 승계하지 않습니다.')
        self.invalidate()
        self.mode.bind('<<ComboboxSelected>>',self.invalidate)
        for v in (self.radius,self.ids):
            v.trace_add('write',self.invalidate)

    def invalidate(self,*_):
        self.preview=self.last=None
        for b in (self.apply,self.undo,self.protect):
            b.configure(state='disabled')

    def show(self,value):
        self.text.configure(state='normal')
        self.text.delete('1.0','end')
        self.text.insert('1.0',value)
        self.text.configure(state='disabled')

    def spec(self):
        return self.mode.current(),self.radius.get(),self.ids.get(),self.reuse.get()

    def fetch(self):
        spec=self.spec()
        mode=list(refresh.MODES)[spec[0]]
        source='브이월드에 사용자 키·서비스 URL과 작업 범위를 보내 건물·주소를 조회합니다.'
        if mode!='buildings':
            source+=' 도로·지형·수계 확인을 위해 서울 열린데이터광장과 해외 AWS 저장소에 파일·지역 타일을 요청할 수 있습니다.'
        decline='아니요를 누르면 저장된 비교 자료만 찾습니다.' if spec[3] else '아니요를 누르면 비교를 중단합니다.'
        allowed=messagebox.askyesno('부분 갱신 · 이번 조회',
            source+'\n접속 IP와 요청 기록은 각 제공처 정책에 따라 처리됩니다. 자료별 저장·가공 근거가 있으면 예를 누르세요.\n\n'
            +decline+'\n이번 비교의 외부 접속을 허용할까요?',parent=self.owner.w,default=messagebox.NO)
        if not allowed and not spec[3]:
            return
        self.invalidate()
        locks=[v.strip() for v in spec[2].split(',') if v.strip()]
        owner=self.owner
        def preview():
            radius=int(spec[1]) if mode=='expand' else None
            return refresh.preview(owner.folder,owner.dest('비교'),mode,radius,locks,reuse=spec[3],allow_network=allowed)
        def done(result):
            if self.spec()==spec:
                self.ready(result)
            else:
                owner.status.set('조건이 변경되어 다시 조회해야 합니다.')
        owner.launch(preview,done)

    def load(self):
        p=filedialog.askopenfilename(parent=self.owner.w,title='이 원본의 변경예고.json 선택',
                                    initialdir=self.owner.folder/'대지검토',filetypes=[('비교','변경예고.json')])
        if p:
            def read():
                path=Path(p).resolve()
                if not path.is_relative_to((self.owner.folder/'대지검토').resolve()):
                    raise ValueError('선택한 원본 아래의 비교를 지정하세요.')
                info=refresh.read(path)
                if info['source']!=refresh.hashes(self.owner.folder):
                    raise ValueError('변경 전 원본 또는 입력이 일치하지 않습니다.')
                return path.parent,info
            self.owner.launch(read,self.ready)

    def ready(self,result):
        self.invalidate()
        path,info=self.preview=result
        r=info['report']
        lines=[f"{refresh.MODES[r['mode']]}    |    건물 {r['before']} → {r['after']}동"]
        if 'roadChange' in r:
            road=r['roadChange']
            lines.extend(f'{title}   {road[k][0]} → {road[k][1]}' for k,title in
                         [('roadFootprint','도로 영역'),('triangles','지형 삼각형'),('walk','보도 요소')])
            lines.append('도로 윤곽 변경' if road['changed'] else '도로 윤곽 동일')
        if info.get('reused'):
            lines.insert(0,'이전 조회 재사용 · 새 조회를 원하시면 재사용 체크를 해제하세요.')
        lines+=r['warnings']
        for k,ids in r['building'].items():
            lines.append(f'{k}    {len(ids)}건')
            if k not in ('동일','기존 범위 유지'):
                lines.append('  '+', '.join(ids))
        self.show('\n'.join(lines))
        self.apply.configure(state='normal')
        self.undo.configure(state='normal')
        self.owner.status.set('변경 내역을 확인한 뒤 저장하세요. 입력과 후보가 변경되면 적용이 중단됩니다.')
        if (path/'갱신본').is_dir():
            self.published(path/'갱신본',open_view=False)

    def commit(self):
        path,info=self.preview
        formats=[('3dm',),('skp',),('skp','3dm')][self.formats.current()]
        self.owner.launch(lambda:refresh.apply_preview(self.owner.folder,path,info,formats),self.published)

    def published(self,path,open_view=True):
        import os
        self.last=path
        self.protect.configure(state='normal')
        self.apply.configure(state='disabled')
        self.owner.status.set('갱신본 · '+str(path))
        if open_view:
            os.startfile(str(path))

    def restore(self):
        path,_=self.preview
        self.owner.launch(lambda:refresh.rollback(self.owner.folder,path))

    def merge(self):
        source=filedialog.askopenfilename(parent=self.owner.w,title='보호_ 표시한 설계 파일 선택',
                  initialdir=self.owner.folder,filetypes=[('설계 파일','*.3dm *.skp')])
        if source:
            target=self.last
            self.owner.launch(lambda:protect.carry(source,target))
