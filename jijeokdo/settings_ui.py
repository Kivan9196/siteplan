"""Personal data and local input manager for siteplan."""
import os
from pathlib import Path
from queue import Queue,Empty
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from . import disclosure
from . import preferences as p, templates as sheets, outputs
from .workspace_ui import DEEP,INK,MINT,PAPER,BASE,MUTED,ACCENT,FONT
from .site3d.actual import DEFAULTS, LABELS


class Settings(tk.Toplevel):
    def __init__(self,app,tab=0):
        super().__init__(app)
        self.withdraw()
        self.app=app
        self.title('지적도 및 대지 생성  |  데이터 설정')
        self.transient(app.winfo_toplevel())
        self.configure(bg=PAPER)
        self.before=old=p.current()
        self.vars={}
        self.choices={}
        self.buttons=[]
        self.pages=[]
        for key,val in old.items():
            if isinstance(val,list):
                for i,x in enumerate(val):
                    self.vars[key+str(i)]=tk.StringVar(self,value=x)
            elif isinstance(val,bool):
                self.vars[key]=tk.BooleanVar(self,value=val)
            else:
                self.vars[key]=tk.StringVar(self,value='' if key in ('key','birth') else val)
        self.vars['remove']=tk.BooleanVar(self)
        self.notice=tk.StringVar(self,value=p.problem or '설정은 이 PC의 현재 Windows 계정에 저장됩니다.')
        header=tk.Frame(self,bg=DEEP,padx=24,pady=14)
        header.pack(fill='x')
        tk.Label(header,text='지적도 및 대지 생성',bg=DEEP,fg=MINT,font=(FONT,-20,'bold')).pack(side='left')
        tk.Label(header,text='  ·  데이터 설정',bg=DEEP,fg=PAPER,font=(FONT,-19,'bold')).pack(side='left')
        tk.Label(header,text='개인 설정   ·   로컬 저장',bg=DEEP,fg=MINT,font=(FONT,-13)).pack(side='right')
        nav=tk.Frame(self,bg=PAPER,padx=16,pady=9)
        nav.pack(fill='x')
        for i,title in enumerate(('사용 현황','API · 로그인','도곽 · 로고','자료 폴더','자료 출처','출력 버전')):
            b=ttk.Button(nav,text=title,style='Nav.TButton',command=lambda i=i:self.show(i))
            b.pack(side='left',expand=True,fill='x')
            self.buttons.append(b)
        footer=ttk.Frame(self,padding=(20,11))
        footer.pack(fill='x',side='bottom')
        ttk.Button(footer,text='저장하고 닫기',style='Action.TButton',command=self.save).pack(side='right')
        ttk.Button(footer,text='취소',style='Quiet.TButton',command=self.destroy).pack(side='right',padx=9)
        ttk.Label(footer,textvariable=self.notice,style='Help.TLabel',wraplength=420).pack(side='left')
        ttk.Separator(self).pack(side='bottom',fill='x')
        self.area=area=tk.Canvas(self,highlightthickness=0,bg=BASE)
        sc=ttk.Scrollbar(self,orient='vertical',command=area.yview)
        sc.pack(side='right',fill='y')
        area.configure(yscrollcommand=sc.set)
        area.pack(expand=True,fill='both')
        self.body=ttk.Frame(area,style='Base.TFrame',padding=(18,14))
        self.item=area.create_window(0,0,anchor='nw',window=self.body)
        area.bind('<Configure>',lambda e:area.itemconfigure(self.item,width=e.width))
        self.body.bind('<Configure>',lambda e:area.configure(scrollregion=area.bbox('all')))
        self.bind('<MouseWheel>',self._scroll)
        self.bind('<Escape>',lambda e:self.destroy())
        for build in (self.overview,self.access,self.sheet,self.files,self.catalog,self.versions):
            self.pages.append(ttk.Frame(self.body,style='Base.TFrame'))
            build()
        self.show(tab)
        self.update_idletasks()
        root=app.winfo_toplevel()
        width=min(832,self.winfo_screenwidth()-24)
        height=min(860,self.winfo_screenheight()-84)
        x=max(0,min(self.winfo_screenwidth()-width-16,root.winfo_rootx()+(root.winfo_width()-width)//2))
        y=max(0,min(self.winfo_screenheight()-height-74,root.winfo_rooty()+(root.winfo_height()-height)//2))
        self.minsize(min(715,width),min(height,500))
        self.geometry(f'{width}x{height}+{x}+{y}')
        self.deiconify()
        self.grab_set()
        self.focus_set()

    def _scroll(self,e):
        if self.body.winfo_height()>self.area.winfo_height():
            self.area.yview_scroll(-int(e.delta/120)*3,'units')

    def get(self,key):
        return self.vars[key].get()

    def show(self,i):
        for n,(page,b) in enumerate(zip(self.pages,self.buttons)):
            b.configure(style=('Selected' if n==i else 'Nav')+'.TButton')
            page.pack_forget()
        if i==0:
            self.update_status()
        self.pages[i].pack(fill='x')
        self.area.yview_moveto(0)

    def card(self,title,desc=''):
        frame=ttk.Frame(self.pages[-1],padding=(18,12))
        frame.pack(fill='x',pady=(0,10))
        ttk.Label(frame,text=title,style='Field.TLabel').pack(anchor='w')
        if desc:
            ttk.Label(frame,text=desc,style='Help.TLabel',wraplength=605).pack(anchor='w',pady=(4,0))
        return frame

    def row(self,frame,title='',width=14):
        r=ttk.Frame(frame)
        r.pack(fill='x',pady=(8,0))
        if title:
            ttk.Label(r,text=title,width=width).pack(side='left')
        return r

    def entry(self,r,key,width=10,stretch=True,mask=False):
        w=ttk.Entry(r,textvariable=self.vars[key],show='●' if mask else '',width=width)
        w.pack(side='left',fill='x',expand=stretch,padx=(0,5))
        return w

    def button(self,r,title,cmd,style='Soft'):
        b=ttk.Button(r,text=title,command=cmd,style=style+'.TButton')
        b.pack(side='left',padx=(2,0))
        return b

    def overview(self):
        f=self.card('개인정보와 이용 범위',disclosure.INTRO)
        self.button(self.row(f),'이용 안내 · 라이선스',lambda:disclosure.show(self))
        f=self.card('현재 선택','입력 중인 설정을 기준으로 표시합니다. 파일 내용과 서비스 권한은 작업할 때 다시 확인합니다.')
        self.statuses=[]
        for i,title in enumerate(['브이월드','국토정보플랫폼','CAD 도곽','자료 파일','출력 환경']):
            r=self.row(f,title,16)
            a=ttk.Label(r,width=16,style='Accent.TLabel')
            a.pack(side='left')
            b=ttk.Label(r,style='Help.TLabel',wraplength=385)
            b.pack(side='left')
            self.statuses.append((a,b))
        r=self.row(f)
        for i,label in enumerate(('인증키 입력','도곽 선택','폴더 지정')):
            self.button(r,label,lambda i=i:self.show(i+1),'Soft' if i==0 else 'Quiet')
        self.button(r,'출력 버전',lambda:self.show(5),'Soft')
        f=self.card('어디에 저장되나요?','키와 신청서 입력값, 개인 경로는 Windows 계정으로 암호화합니다. 국토정보 로그인은 전용 브라우저에서 직접 관리합니다.')
        ttk.Label(f,text=r'%LOCALAPPDATA%\지적도 및 대지 생성',style='Note.TLabel',wraplength=610).pack(anchor='w',pady=(8,0))
        r=self.row(f)
        self.button(r,'개인 폴더 열기',lambda:os.startfile(p.directory()))
        self.button(r,'설정 초기화',self.reset,'Quiet')
        ttk.Label(f,text='작업 결과·캐시·브라우저 기록은 별도로 남습니다. 공유할 때는 공개 준비용 소스만 사용하세요.',
                  wraplength=605,style='Help.TLabel').pack(anchor='w',pady=(8,0))

    def output_values(self):
        return {key:self.get(key) for key in outputs.KEYS}

    def versions(self):
        f=self.card('설치된 프로그램','자동으로 두면 지원되는 최신 버전을 사용합니다. 목록에 없으면 실행 파일을 직접 지정하세요.')
        self.pickers={}
        self.options={}
        self.hints={}
        for key,label in outputs.TITLES.items():
            r=self.row(f,label,13)
            box=ttk.Combobox(r,state='readonly',width=18)
            box.pack(side='left',fill='x',expand=True,padx=(0,6))
            box.bind('<<ComboboxSelected>>',lambda e,key=key:self.pick_version(key))
            self.pickers[key]=box
            self.button(r,'직접 찾기',lambda key=key:self.browse_program(key),'Quiet')
            note=ttk.Label(f,style='Help.TLabel',wraplength=570)
            note.pack(anchor='w',padx=(104,0),pady=(2,0))
            self.hints[key]=note
        f=self.card('저장할 파일 버전','SKP는 선택한 SketchUp에서 저장합니다. 3DM과 도면은 하위 버전도 선택할 수 있습니다.')
        for key,title,codes in [('3dm','Rhino · 3DM',['6','7','8']),
                                ('dwg','DWG · DXF',['ACAD2010','ACAD2013','ACAD2018'])]:
            r=self.row(f,title,13)
            box=ttk.Combobox(r,state='readonly',width=22)
            box.pack(side='left',fill='x',expand=True)
            self.pickers[key]=box
            self.options[key]=['',*codes]
            box.bind('<<ComboboxSelected>>',lambda e,key=key:self.pick_version(key))
        self.output_label=ttk.Label(f,style='Accent.TLabel',wraplength=620)
        self.output_label.pack(anchor='w',pady=(12,2))
        self.output_note=ttk.Label(f,style='Help.TLabel',wraplength=610)
        self.output_note.pack(anchor='w',pady=(2,0))
        r=self.row(f)
        self.button(r,'다시 검색',self.scan)
        self.button(r,'모두 자동으로',self.reset_versions,'Quiet')
        self.scan()

    def scan(self):
        self.found=outputs.discover(self.output_values())
        self.refresh_versions()

    def reset_versions(self):
        for key in outputs.KEYS:
            self.vars[key].set('')
        self.scan()

    def browse_program(self,key):
        value=filedialog.askopenfilename(parent=self,title=outputs.TITLES[key]+' 실행 파일 선택',
                                         filetypes=[('Windows 실행 파일','*.exe')])
        if not value:
            return
        old=self.get(key)
        self.vars[key].set(str(Path(value).resolve()))
        self.scan()
        if key in self.version_errors:
            problem=self.version_errors[key]
            self.vars[key].set(old)
            self.scan()
            messagebox.showwarning('실행 파일 확인',problem,parent=self)

    def pick_version(self,key):
        index=self.pickers[key].current()
        if index>=0:
            self.vars[key].set(self.options[key][index])
            self.refresh_versions()

    def refresh_versions(self):
        profile=self.output_values()
        selected,labels,errors,summary=outputs.describe(profile,self.found)
        self.version_errors=errors
        for key,rows in self.found.items():
            box=self.pickers[key]
            auto=next((r for r in rows if r['supported']),None)
            auto_label=auto['label'] if auto else '지원 버전 없음' if rows else '설치 미확인'
            names=['자동  ·  '+auto_label]
            values=['']
            for row in rows:
                names.append(row['label']+('' if row['supported'] else '  ·  사용 불가'))
                values.append(row['path'])
            if profile[key] not in values:
                names.append('저장된 경로 확인 필요')
                values.append(profile[key])
            self.options[key]=values
            box['values']=names
            box.current(values.index(profile[key]))
            row=selected[key]
            hints={'sketchup':row['note'] if row else '3DM만 선택해서 생성할 수 있습니다.',
                   'rhino':'선택한 Rhino에서 계획고·자동 보정 창을 엽니다.' if row else '3DM은 생성할 수 있습니다. 자동 열기는 생략합니다.',
                   'cad':'설치 연도와 도면 규격 연도가 다를 수 있습니다.' if row else '기본 도면 형식은 2013입니다.',
                   'oda':'DWG로 변환한 뒤 실제 파일 버전을 확인합니다.' if row else 'DWG 변환기가 없어 DXF만 저장합니다.'}
            self.hints[key].configure(text=errors.get(key,hints[key]))
        from . import cad_versions,rhino_versions
        defaults={'dwg':cad_versions.format_for(selected['cad'])[4:],
                  '3dm':str(rhino_versions.format_for(selected['rhino']))}
        for key,prefix in [('3dm','3DM '),('dwg','CAD ')]:
            codes=self.options[key]
            box=self.pickers[key]
            box['values']=['자동  ·  '+prefix+defaults[key]]+[prefix+c.replace('ACAD','') for c in codes[1:]]
            if profile[key] in codes:
                box.current(codes.index(profile[key]))
            else:
                box.set('저장 형식 확인 필요')
        self.output_label.configure(text='예상 출력   '+summary)
        self.output_note.configure(text=next(iter(errors.values()),'새로 생성하는 파일에 적용됩니다. 기존 파일은 그대로 유지됩니다.'))

    def update_status(self):
        from . import shot3d
        _,_,errors,summary=outputs.describe(self.output_values(),self.found)
        root=Path(self.get('actual') or p.location('actual',{}))
        count=sum((root/name).is_file() for name in DEFAULTS.values())
        existing=self.before['key'] and not self.get('remove')
        values=[
            ('입력 중' if self.get('key') else '저장됨' if existing else '키 필요','주소 검색 · 2D 지적/건물 · 영상   /   연결 확인은 별도'),
            ('직접 로그인' if shot3d.browser() else '브라우저 필요','수치지형도 · 정사영상 신청 시 사용'),
            ('사용자 DXF' if self.get('template') else '기본 도곽',Path(self.get('template')).name or '로고 없는 가로형 도곽 포함'),
            (f'{count} / {len(DEFAULTS)}개 확인',('지적 SHP 사용' if self.get('local_shp') else '지적 API 사용')+' · 실제자료 폴더의 기본 파일 수'),
            ('선택 확인' if errors else '저장 형식',summary)]
        for (a,b),(state,desc) in zip(self.statuses,values):
            a.configure(text=state)
            b.configure(text=desc)

    def access(self):
        f=self.card('브이월드 Open API','본인 인증키와 발급 시 등록한 서비스 URL을 입력하세요. 연결 확인은 고정 범위로 2D API를 한 번 조회합니다.')
        r=self.row(f,'API 인증키')
        self.entry(r,'key',mask=True)
        self.test_btn=self.button(r,'연결 확인',self.test)
        r=self.row(f,'서비스 URL')
        self.entry(r,'domain')
        r=self.row(f)
        ttk.Label(r,text='저장된 키가 있습니다. 교체할 때만 입력하세요.' if self.before['key'] else '저장된 키가 없습니다.',
                  style='Help.TLabel').pack(side='left')
        ttk.Checkbutton(r,text='저장된 키 삭제',variable=self.vars['remove']).pack(side='right')
        self.result=ttk.Label(f,style='Note.TLabel',wraplength=605)
        self.result.pack(anchor='w')
        for k in ('key','domain','remove'):
            self.vars[k].trace_add('write',lambda *_:self.result.configure(text=''))
        f=self.card('국토정보플랫폼','수치지형도나 정사영상이 필요할 때 전용 브라우저에서 직접 로그인하거나 로그아웃하세요. 아이디와 비밀번호는 앱에 입력하지 않습니다.')
        r=self.row(f)
        self.login_btn=self.button(r,'로그인 창 열기',self.login)
        ttk.Checkbutton(r,text='신청서 입력값 저장 · 자동 입력 (선택)',variable=self.vars['auto'],command=self.toggle).pack(side='left',padx=10)
        r=self.row(f,'생년월일')
        self.birth=self.entry(r,'birth',14,False,True)
        ttk.Label(r,text='  사용 목적   ').pack(side='left')
        from .order_form import OPTIONS
        self.purpose=ttk.Combobox(r,textvariable=self.vars['purpose'],values=OPTIONS,width=28)
        self.purpose.pack(side='left',fill='x',expand=True)
        self.submit_check=ttk.Checkbutton(self.row(f),text='로그인 후 수치지도 자동 신청 · 다운로드',
                                         variable=self.vars['auto_submit'])
        self.submit_check.pack(side='left')
        self.review=False
        self.review_btn=self.button(self.submit_check.master,'준수사항 다시 확인',self.review_terms)
        ttk.Label(f,text='생년월일 8자리(YYYYMMDD) · 사용 목적은 목록에서 선택하세요.\n자동 신청은 저장 시 승인한 준수사항이 같을 때만 동의와 제출을 진행합니다.\n저장된 생년월일은 비워 두면 유지합니다. 자동 입력을 끄고 저장하면 신청서 정보가 삭제됩니다.',
                  style='Help.TLabel',wraplength=610).pack(anchor='w',pady=(8,0))
        self.toggle()

    def review_terms(self):
        self.review=True
        self.notice.set('저장하고 닫기를 누르면 최신 준수사항을 다시 확인합니다.')

    def toggle(self):
        for widget in (self.birth,self.purpose,self.submit_check,self.review_btn):
            widget.configure(state='normal' if self.get('auto') else 'disabled')
        if not self.get('auto'):
            self.vars['auto_submit'].set(False)

    def key(self):
        val=self.get('key').strip()
        if self.get('remove'):
            if val:
                raise ValueError('저장된 키 삭제와 새 키 입력 중 하나만 선택하세요.')
            return ''
        return val or self.before['key']

    def async_run(self,btn,task,finish):
        q=Queue()
        btn.configure(state='disabled')
        def run():
            try:
                q.put(task())
            except ValueError as ex:
                q.put(str(ex))
            except Exception:
                q.put('연결에 실패했습니다. 네트워크와 설치 환경을 확인하세요.')
        def poll():
            try:
                value=q.get_nowait()
            except Empty:
                self.after(100,poll)
                return
            btn.configure(state='normal')
            finish(value)
        threading.Thread(target=run,daemon=True).start()
        self.after(100,poll)

    def test(self):
        try:
            pair=p.check_access(self.key(),self.get('domain'))
        except ValueError as e:
            self.result.configure(text=str(e))
            return
        if not disclosure.permit(self,'test'):
            return
        self.result.configure(text='브이월드 연결 확인 중…')
        def finish(status):
            if self.result.cget('text'):
                self.result.configure(text=status)
        self.async_run(self.test_btn,lambda:p.test_vworld(*pair),finish)

    def login(self):
        if not disclosure.permit(self,'ngii'):
            return
        from . import ngii
        def open_login():
            return '전용 브라우저를 열었습니다.' if ngii.open_browser(show=True) else 'Chrome 또는 Edge 설치와 전용 창을 확인하세요.'
        self.async_run(self.login_btn,open_login,self.notice.set)

    def sheet(self):
        f=self.card('도곽 원본','기본 도곽은 회사 정보 없이 사용할 수 있습니다. 사용자 도곽은 원점이 왼쪽 아래이고 단위가 mm인 DXF를 준비하세요.')
        r=self.row(f,'DXF 파일')
        self.entry(r,'template').configure(state='readonly')
        self.button(r,'파일 선택',self.browse_sheet)
        self.button(r,'기본 도곽',self.builtin,'Quiet')
        r=self.row(f,'도곽 블록')
        self.block=ttk.Combobox(r,textvariable=self.vars['block'],state='readonly',width=16)
        self.block.pack(side='left',fill='x',expand=True)
        self.block.bind('<<ComboboxSelected>>',lambda e:self.block_info())
        ttk.Label(r,text='   방위표   ').pack(side='left')
        self.north=ttk.Combobox(r,textvariable=self.vars['north'],state='readonly',width=15)
        self.north.pack(side='left',fill='x',expand=True)
        ttk.Label(r,text='  배율  ').pack(side='left')
        self.fields=[self.entry(r,'north_scale',5,False)]
        self.tags_hint=ttk.Label(f,style='Note.TLabel',wraplength=600)
        self.tags_hint.pack(anchor='w',pady=(6,0))
        f=self.card('크기와 지도 영역   ·   mm','도곽 전체 크기와 지도를 넣을 안쪽 사각형을 지정하세요. A3 원본 420 × 297 mm는 2배로 계산합니다.')
        r=self.row(f,'도곽 크기')
        for k,t in [('width','폭'),('height','높이')]:
            ttk.Label(r,text=t+'  ').pack(side='left')
            self.fields.append(self.entry(r,k,8))
        ttk.Label(r,text='   도곽 배율  ').pack(side='left')
        self.factor=ttk.Combobox(r,textvariable=self.vars['factor'],values=('1','2'),width=4,state='readonly')
        self.factor.pack(side='left')
        self.preset=self.button(r,'A3 값 입력',self.a3,'Quiet')
        r=self.row(f,'지도 범위')
        for i,t in enumerate(('왼쪽','아래','오른쪽','위')):
            ttk.Label(r,text=t+'  ').pack(side='left')
            self.fields.append(self.entry(r,'frame'+str(i),7))
        f=self.card('문자 속성 · 로고','도곽 블록의 ATTDEF 이름을 입력하세요. 사용하지 않는 항목은 비워 두세요. 로고 교체는 선택 사항입니다.')
        r=self.row(f)
        for i,t in enumerate(('사업명','도면명','축척','페이지')):
            ttk.Label(r,text=t+'  ').pack(side='left')
            self.fields.append(self.entry(r,'tags'+str(i),9))
        r=self.row(f,'PDF 호환 AI')
        self.fields.append(self.entry(r,'logo'))
        self.fields.append(self.button(r,'선택',self.pick_logo))
        ttk.Label(r,text='   로고 블록  ').pack(side='left')
        self.logo=ttk.Combobox(r,textvariable=self.vars['logo_block'],state='readonly',width=14)
        self.logo.pack(side='left')
        r=self.row(f)
        self.button(r,'샘플 도곽 저장',self.export_sample)
        self.button(r,'도곽 시험 DXF 만들기',self.proof,'Quiet')
        ttk.Label(r,text='   샘플은 로고와 개인 설정을 제외합니다.',style='Help.TLabel').pack(side='left')
        self.refresh_sheet()

    def export_sample(self):
        try:
            path=sheets.sample()
            self.notice.set('샘플 도곽 저장 완료  ·  '+path.name)
            os.startfile(path.parent)
        except Exception as e:
            self.notice.set('샘플 도곽 확인 필요  ·  '+p.safe_message(e)[:128])

    def pick_logo(self):
        path=filedialog.askopenfilename(parent=self,title='로고 선택',filetypes=[('Adobe Illustrator','*.ai')])
        if path:
            self.vars['logo'].set(path)

    def browse_sheet(self):
        path=filedialog.askopenfilename(parent=self,title='도곽 선택',filetypes=[('DXF','*.dxf')])
        if path:
            try:
                p.outside_source(path)
                data=sheets.inspect(path)
            except (ValueError,OSError) as exc:
                self.notice.set(str(exc))
                return
            self.builtin()
            self.vars['template'].set(path)
            standard=(sheets.NORTH in data and set(data.get(sheets.BUILTIN,()))==set(sheets.TAGS))
            self.vars['block'].set(sheets.BUILTIN if standard else (next(iter(data)) if len(data)==1 else ''))
            if standard:
                self.vars['north'].set(sheets.NORTH)
            self.refresh_sheet(data)

    def builtin(self):
        for k,v in p.defaults().items():
            if k not in ('template','width','height','block','frame','tags','north','north_scale','factor','logo','logo_block'):
                continue
            if isinstance(v,list):
                for i,x in enumerate(v):
                    self.vars[k+str(i)].set(x)
            else:
                self.vars[k].set(v)
        self.refresh_sheet()

    def a3(self):
        for k,x in zip(('width','height','factor','frame0','frame1','frame2','frame3'),(420,297,2,17,21.31,410,269)):
            self.vars[k].set(x)

    def refresh_sheet(self,choices=None):
        path=self.get('template')
        try:
            self.choices=choices or (sheets.inspect(path) if path else {})
        except (ValueError,OSError):
            self.choices={}
        self.block.configure(values=list(self.choices))
        for box in (self.north,self.logo):
            box.configure(values=['']+[x for x in self.choices if x!=sheets.SPACE])
        for w in (self.block,self.north,self.logo,self.factor):
            w.configure(state='readonly' if path else 'disabled')
        for w in self.fields+[self.preset]:
            w.configure(state='normal' if path else 'disabled')
        self.block_info()

    def block_info(self):
        if not self.get('template'):
            desc='기본 도곽 사용 중   ·   방위표 포함   ·   로고 없음'
        elif not self.choices:
            desc='파일을 읽지 못했습니다. DXF를 다시 선택하거나 기본 도곽을 사용하세요.'
        elif self.get('block') not in self.choices:
            desc='도곽으로 쓸 블록 또는 모델 공간 전체를 선택하세요.'
        else:
            desc='문자 속성   '+('  ·  '.join(self.choices[self.get('block')][:12]) or '직접 연결할 속성이 없습니다.')
        self.tags_hint.configure(text=desc)

    def catalog(self):
        f=self.card('온라인 조회','새 작업을 시작하거나 조회 기능을 실행할 때 다음 서비스에 요청합니다. 자료 제공 범위와 결과는 지역에 따라 달라집니다.')
        for name,hint in [
            ('브이월드','주소 또는 지도 범위로 지적·건물·도로를 조회합니다. 발급받은 키와 서비스 URL을 사용합니다.'),
            ('토지이음','필지 식별번호와 용도지역을 이용해 건폐율·용적률 등 규제 자료를 확인합니다.'),
            ('국토정보플랫폼','도엽을 검색하고 수치지형도·정사영상을 신청합니다. 로그인과 신청서 정보는 선택 사항입니다.'),
            ('서울 열린데이터광장','서울 지역의 등고선과 표고점 자료를 내려받아 지형을 보완합니다.'),
            ('Copernicus · ESA','해당 구역의 광역 지형과 지표 피복 타일을 사용합니다. 측량 성과와 다르며 조감·수역 구분을 돕습니다.')]:
            r=self.row(f,name,22)
            ttk.Label(r,text=hint,style='Help.TLabel',wraplength=405).pack(side='left')
        f=self.card('내가 선택하는 자료','DXF·SHP·GLB·CSV·XLSX와 도곽을 로컬에서 읽습니다. 자료 안의 회사명, 주소, 소유 정보가 결과에 포함될 수 있습니다.')
        ttk.Label(f,text='03 도면의 조감도와 항공사진은 기본 선택이고 3D 건물 형상 저장은 별도 선택입니다. 사용 권한을 확인한 뒤 선택해주세요. 2D 연결 확인으로 3D 저장 권한을 확인할 수는 없습니다.',
                  wraplength=605,style='Help.TLabel').pack(anchor='w',pady=(8,0))
        self.button(self.row(f),'자료 폴더 지정',lambda:self.show(3))

    def files(self):
        f=self.card('작업 위치와 외부 자료','빈칸은 개인 폴더 아래의 기본 위치를 씁니다. 폴더를 바꿔도 기존 자료는 이동하지 않습니다.')
        for k,title in zip(p.PATHS,('작업 결과','지적 SHP','지형도 DXF','실제자료')):
            r=self.row(f,title)
            self.entry(r,k)
            self.button(r,'선택',lambda k=k:self.folder(k))
            self.button(r,'기본값',lambda k=k:self.vars[k].set(''),'Quiet')
        r=self.row(f)
        ttk.Checkbutton(r,text='① 주소로 작업본을 만들 때 지적 SHP 사용',variable=self.vars['local_shp']).pack(side='left')
        ttk.Label(f,text='주소 검색과 지도 선택·3D 조회에는 브이월드 인증키가 필요합니다. 수치지형도는 작업본 폴더의 DXF를 우선합니다.',
                  style='Help.TLabel',wraplength=610).pack(anchor='w',pady=(5,0))
        f=self.card('실제자료 폴더에서 찾는 파일','④ 대지 모델링에서 개별 파일도 선택할 수 있습니다. 이름이 같아도 자료 형식과 좌표를 확인하세요.')
        for i,(k,name) in enumerate(DEFAULTS.items()):
            if i%2==0:
                r=self.row(f)
            ttk.Label(r,text=LABELS[k],width=18,style='Field.TLabel').pack(side='left')
            ttk.Label(r,text=name,width=21,style='Help.TLabel').pack(side='left')

    def folder(self,key):
        val=filedialog.askdirectory(parent=self,mustexist=True,title='개인 폴더 선택')
        if val:
            self.vars[key].set(val)

    def values(self):
        d={k:self.get(k) for k in p.DEFAULTS if k in self.vars}
        d.update(key=self.key(),birth=d['birth'].strip() or self.before['birth'],
                 factor=int(d['factor']),frame=[self.get('frame'+str(i)) for i in range(4)],
                 tags=[self.get('tags'+str(i)) for i in range(4)])
        return d

    def proof(self):
        try:
            d=self.values()
            d.update(key='',auto=False,domain='',local_shp=False,**dict.fromkeys(p.PATHS,''))
            path=sheets.proof(p.validate(d))
        except Exception as e:
            self.notice.set('도곽 확인 필요  ·  '+p.safe_message(e)[:128])
            return
        self.notice.set('시험 DXF 저장과 재열기 확인 완료')
        os.startfile(path.parent)

    def save(self):
        try:
            if not self.app._can_run():
                return
            d=self.values()
            d['notice']=self.before['notice']
            if d['auto'] and d['auto_submit'] and (
                    not self.before['auto_submit'] or self.review or d['birth']!=self.before['birth']
                    or d['purpose']!=self.before['purpose']):
                from . import order_form
                if d['purpose'] not in order_form.OPTIONS:
                    raise ValueError('사용 목적을 목록에서 선택하세요.')
                p.validate(dict(d,auto_submit=False))
                text=order_form.current_terms()
                sign=order_form.digest(text)
                if (self.review or not self.before['auto_submit'] or sign!=d['notice'] or d['birth']!=self.before['birth']
                        or d['purpose']!=self.before['purpose']):
                    if not messagebox.askyesno('국토정보플랫폼 · 수치지도 자동 신청',
                            '현재 전용 창의 로그인 계정으로 수치지도 DXF만 신청합니다.\n'
                            '생년월일과 사용 목적을 Windows 계정으로 암호화해 이 PC에 저장합니다.\n'
                            f"사용 목적  ·  {d['purpose']}\n\n[국토정보플랫폼 준수사항]\n{text}\n\n"
                            '위 내용에 동의하며, 이후 이 PC에서 수치지도를 받을 때 같은 준수사항에 자동으로 동의하고 '
                            '입력값을 전송해 다운로드할까요?\n\n문구가 바뀌면 자동 제출을 멈춥니다. '
                            '자동 신청을 끄고 저장하면 철회됩니다. 계정을 바꿀 때 먼저 끄세요.',
                            parent=self,default=messagebox.NO):
                        return
                    d['notice']=sign
            elif d['auto'] and (not self.before['auto'] or d['birth']!=self.before['birth'] or d['purpose']!=self.before['purpose']) and not messagebox.askokcancel(
                    '신청서 입력값 저장 · 선택','수치지형도 신청서 작성에 생년월일·사용 목적을 씁니다. 이 PC에 Windows 계정으로 암호화해 저장하고 신청 때 국토정보플랫폼 페이지에 입력합니다.\n\n'
                    '선택을 끄고 저장하거나 설정을 초기화하면 삭제합니다. 거절해도 직접 입력할 수 있습니다. 사이트 동의·제출은 직접 진행하세요.\n\n저장과 자동 입력을 켤까요?',default=messagebox.CANCEL,parent=self):
                return
            p.save(d)
        except (ValueError,OSError) as e:
            self.notice.set(str(e))
            return
        self.destroy()
        self.app.profile_changed(self.before)

    def reset(self):
        if not messagebox.askyesno('개인 설정 초기화',
                '저장된 키, 신청서 입력값과 경로 설정을 지울까요?\n작업 파일, 조례, 캐시와 전용 브라우저 로그인은 유지됩니다.',parent=self):
            return
        try:
            p.reset()
        except (ValueError,OSError) as e:
            self.notice.set(str(e))
            return
        self.destroy()
        self.app.profile_changed(self.before)
