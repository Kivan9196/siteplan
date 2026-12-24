"""Local notices and scoped, in-memory network choices for the desktop UI."""
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parents[1]
DOCS = (('개인정보 · 자료 이용', 'PRIVACY.md'), ('프로그램 · MIT', 'LICENSE'),
        ('외부 구성요소', 'THIRD_PARTY_NOTICES.md'))
INTRO = ('주소·지번과 인증키는 선택한 조회에 쓰입니다. 개인 설정과 작업 파일은 이 PC에 남습니다.\n'
         '프로그램은 MIT로 공개합니다. 도면·지도·영상은 각 제공처의 저장·가공·공유 조건을 확인하세요.')
SERVICES = {
    'map': ('지도 조회 및 작업 파일', '브이월드에 주소·지번 또는 좌표 범위, 인증키와 서비스 URL을 보냅니다. '
            '도면 작업에는 토지이음의 필지별 규제 조회가 포함될 수 있습니다.\n'
            '결과와 캐시는 이 PC에 남습니다. 인증키만으로 저장·가공 권한이 생기지 않습니다.\n'
            '해당 자료의 저장·가공 근거를 확인한 경우에만 예를 누르세요. 불확실하면 아니요를 선택하세요.'),
    'test': ('브이월드 연결 확인', '입력한 키·서비스 URL과 고정된 시험 범위를 브이월드에 전송합니다.'),
    'model': ('지형·토지피복 자료', '서울 열린데이터광장의 자료 파일, 해외 AWS 공개 저장소의 ESA WorldCover와 '
              'Copernicus 지형 타일을 필요할 때 요청합니다. 타일 번호로 대략적인 지역을 알 수 있습니다.'),
    'ngii': ('국토정보플랫폼', '국토정보플랫폼에 전용 브라우저로 접속합니다. 로그인 상태와 도엽 번호가 쓰일 수 있습니다. '
             '자동 받기를 켜면 비교도를 만들 때도 빠진 도엽을 확인합니다. '
             '신청서 자동 입력을 선택했다면 생년월일·사용 목적이 해당 웹페이지에 입력됩니다. 자동 신청을 별도 승인한 경우 같은 준수사항의 수치지도에만 동의하고 다운로드를 요청합니다.'),
    'sites': ('외부 사이트 열기', '기본 브라우저에서 토지이음과 브이월드를 엽니다. 지번이 클립보드에 복사될 수 있습니다.'),
    'imagery': ('항공사진 화면 비교', '브이월드에 인증키, 서비스 URL과 횡단보도 주변 영상 타일 번호를 보냅니다. 화면 표시용입니다.'),
    'preview': ('브이월드 지도 미리보기', '브이월드 3D 지도에 키, 서비스 URL, 모델 중심 위치를 전달합니다.'),
}


def show(parent):
    panel = tk.Toplevel(parent)
    panel.title('이용 안내  |  지적도 및 대지 생성')
    panel.transient(parent.winfo_toplevel())
    panel.geometry(f'{min(810,panel.winfo_screenwidth()-48)}x{min(650,panel.winfo_screenheight()-110)}')
    area = ttk.Frame(panel, padding=18)
    area.pack(fill='both', expand=True)
    ttk.Label(area, text='이용 안내와 라이선스', font=('맑은 고딕', 16, 'bold')).pack(anchor='w', pady=(0,12))
    bar = ttk.Frame(area)
    bar.pack(side='bottom', fill='x', pady=(12,0))
    tabs = ttk.Notebook(area)
    tabs.pack(fill='both', expand=True)
    for label, filename in DOCS:
        body = ScrolledText(tabs, wrap='word', font=('맑은 고딕', 10), padx=18, pady=14,
                            relief='flat', spacing2=4, spacing3=6, fg='#193c46', bg='white')
        tabs.add(body.master, text='  '+label+'  ')
        try:
            value=(ROOT/filename).read_text('utf8')
            if filename=='LICENSE':
                body.insert('end',value)
            else:
                body.tag_configure('title',font=('맑은 고딕',13,'bold'),foreground='#006b60',spacing3=10)
                body.tag_configure('section',font=('맑은 고딕',11,'bold'),foreground='#113c49',spacing1=9)
                body.tag_configure('item',lmargin1=2,lmargin2=16)
                for line in value.splitlines():
                    if line.startswith('# '):
                        body.insert('end',line[2:]+'\n','title')
                    elif line.startswith('## '):
                        body.insert('end',line[3:]+'\n','section')
                    elif line.startswith('- '):
                        body.insert('end','•  '+line[2:]+'\n','item')
                    elif line.strip():
                        body.insert('end',line+'\n')
        except OSError:
            body.insert('end', filename+'을 읽을 수 없습니다. 배포본 원문을 확인하세요.')
        body.config(state='disabled')
    old = parent.grab_current()

    def close():
        panel.destroy()
        if old and old.winfo_exists():
            old.grab_set()

    def reset():
        parent.winfo_toplevel()._network_choices = set()
        if hasattr(parent, 'app'):
            parent.app.winfo_toplevel()._network_choices = set()
        status.config(text='다음 조회 때 다시 묻습니다.')

    ttk.Button(bar, text='이번 실행의 조회 허용 지우기', command=reset).pack(side='left')
    status=ttk.Label(bar)
    status.pack(side='left',padx=8)
    ttk.Button(bar, text='닫기', command=close, style='Soft.TButton').pack(side='right')
    panel.bind('<Escape>', lambda _: close())
    panel.protocol('WM_DELETE_WINDOW', close)
    panel.grab_set()
    return panel


def permit(parent, key, *, optional=False):
    root = getattr(parent,'app',parent).winfo_toplevel()
    choices = root.__dict__.setdefault('_network_choices', set())
    if key in choices:
        return True
    title, text = SERVICES[key]
    question = ('자료별 저장·가공 근거를 확인했으며 이번 실행 동안 지도 조회를 허용할까요?'
                if key == 'map' else '이번 실행 동안 이 종류의 접속을 허용할까요?')
    refusal = ('아니요를 누르면 수치지형도 자동 받기만 건너뜁니다.' if optional else
               '거절하면 이번 작업은 중단되며 설정과 로컬 파일은 계속 사용할 수 있습니다.')
    if not messagebox.askyesno(title+' · 선택',
            text+'\n\n접속 IP·요청 기록은 제공처의 정책에 따라 처리됩니다. '
            f'{refusal}\n'
            '자세한 내용과 허용 초기화는 데이터 설정 → 이용 안내에 있습니다.\n\n'
            +question,
            default=messagebox.NO, parent=parent):
        return False
    choices.add(key)
    return True


def scopes(args):
    cmd = args[0]
    result = []
    if (cmd in ('prepare','extend','recommend','build','doctor') or '--query-outlines' in args
            or (cmd=='model' and '--reopen' not in args and '--estimate-cost' not in args)):
        result.append('map')
    if cmd=='model' and 'map' in result:
        result.append('model')
    if cmd=='topo' or '--ngii-ortho' in args or '--auto-topo' in args:
        result.append('ngii')
    if cmd=='sites' or '--open' in args:
        result.append('sites')
    if cmd in ('preview-vworld-buildings','apply-vworld-buildings') or '--live-photo' in args:
        result.append('preview')
    return result


def authorize(parent,args):
    for key in scopes(args):
        if key=='ngii' and '--auto-topo' in args and '--ngii-ortho' not in args:
            if not permit(parent,key,optional=True):
                args.remove('--auto-topo')
        elif not permit(parent,key):
            return False
    if '--estimate-cost' in args:
        return True
    restricted = {'--aerial','--shot3d','--vworld-buildings','apply-vworld-buildings'}
    if restricted.intersection(args):
        return messagebox.askyesno('브이월드 자료 저장 권한',
            '선택한 항공영상·3D 캡처·건물의 저장 및 가공에는 제공기관 승낙 등 별도 이용 근거가 필요합니다. '
            'API 키만으로 권한이 확인되지 않습니다.\n\n'
            '이 작업에 필요한 권한이 있습니까? 불확실하면 아니요를 선택하고 해당 옵션을 꺼 주세요.',
            parent=parent, default=messagebox.NO)
    return True


def credits(folder, *, vworld=True, model=False):
    """Record possible inputs separately from confirmed source evidence."""
    lines = ['지적도 및 대지 생성  |  출처와 이용 범위',
             '검토용 가공 결과입니다. 경계·표고·규제는 측량 성과와 관계기관 원본을 대조하세요.',
             '프로그램 MIT 라이선스는 자료 이용권을 부여하지 않습니다. 출처와 개별 조건을 함께 보존하세요.',
             '아래는 이 작업에 사용할 수 있는 자료입니다. 실제 적용 항목은 도면·완료 기록과 원자료에서 확인하세요.']
    if vworld:
        lines.append('© 브이월드 공간정보 오픈플랫폼  https://www.vworld.kr/  · 지적·건물·도로 등 조회 및 가공')
        lines.append('브이월드 이용약관 https://www.vworld.kr/v4po_prcint_a001.do · 저작권정책 https://www.vworld.kr/v4po_prcint_a006.do')
        lines.append('모델과 도면의 제3자 제공은 원자료별 허용 여부를 별도 확인하세요.')
    lines += ['토지이음  https://www.eum.go.kr/  · 토지이용 규제 확인',
              '국토지리정보원 국토정보플랫폼  https://map.ngii.go.kr/  · 수치지형도 및 정사영상 사용 시',
              '사용자 도곽·지적 파일·측량·영상은 원본의 기관, 자료명, 기준일, 허가 범위를 별도로 기재하세요.']
    if model:
        from .site3d.hydro_data import WORLDCOVER_CREDIT as wc
        from .site3d.regional import NOTICE
        lines += ['서울특별시 서울시 경사도 OA-22241  https://data.seoul.go.kr/dataList/OA-22241/F/1/datasetView.do  · 등고선·표고점 변환·보간 시',
                  '광역지형 가공 시  '+NOTICE,
                  wc['source']+' 사용 시  '+wc['credit'],wc['doi'],wc['licenseUrl'],wc['processing']]
    path = Path(folder)/'자료_출처와_이용안내.txt'
    try:
        with path.open('x',encoding='utf-8-sig') as stream:
            stream.write('\n'.join(lines)+'\n')
    except FileExistsError:
        pass
