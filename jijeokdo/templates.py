"""Unbranded built-in layout and user-selected DXF templates in millimetres."""
import math
from pathlib import Path

BUILTIN='SITEPLAN_FRAME'
NORTH='SITEPLAN_NORTH'
SPACE='(모델 공간 전체)'
TAGS=('PROJECT','DWGTITLE','SCALE','PAGE')
WRAP='SITEPLAN_USER_SHEET'


def inspect(path):
    import ezdxf
    if Path(path).suffix.lower()!='.dxf':
        raise ValueError('도곽은 DXF 파일을 선택하세요.')
    try:
        doc=ezdxf.readfile(path)
    except Exception:
        raise ValueError('도곽 DXF를 읽지 못했습니다. CAD에서 DXF로 다시 저장해 주세요.') from None
    named={b.name:[e.dxf.tag for e in b.query('ATTDEF')]
           for b in doc.blocks if not b.name.startswith('*') and len(b)}
    if len(doc.modelspace()):
        named[SPACE]=[]
    if not named:
        raise ValueError('도곽에 사용할 블록이나 모델 공간 형상이 없습니다.')
    return named


def validate_sheet(profile):
    from .preferences import DEFAULTS
    if not profile['template']:
        for k in ('block','width','height','frame','factor','north','north_scale','logo','logo_block','tags'):
            profile[k]=DEFAULTS[k]
        return
    choices=inspect(profile['template'])
    block=profile['block']
    if block not in choices or block.upper().startswith('JIJEOK_MAP'):
        raise ValueError('DXF에서 도곽 블록이나 모델 공간을 선택하세요.')
    if profile['north'] and (profile['north'] not in choices or profile['north']==SPACE or profile['north']==block):
        raise ValueError('방위표 블록을 확인하세요.')
    if profile['logo'] and (Path(profile['logo']).suffix.lower()!='.ai' or
                            profile['logo_block'] not in choices or profile['logo_block'] in (SPACE,block,profile['north'])):
        raise ValueError('PDF 호환 AI와 원본 DXF의 로고 블록을 지정하세요.')
    try:
        w,h,s=map(float,[profile['width'],profile['height'],profile['north_scale']])
        a,b,c,d=map(float,profile['frame'])
        if (not all(map(math.isfinite,[w,h,a,b,c,d,s])) or not (0<=a<c<=w<=20000 and 0<=b<d<=h<=20000)
                or min(c-a,d-b)<10 or not 0<s<=100000 or profile['factor'] not in (1,2)):
            raise ValueError
    except (TypeError,ValueError):
        raise ValueError('도곽 폭·높이와 안쪽 지도 범위(mm), 방위표 배율을 확인하세요.') from None
    tags=[v.strip() for v in profile['tags']]
    assigned=[v.upper() for v in tags if v]
    if len(tags)!=4 or len(assigned)!=len(set(assigned)):
        raise ValueError('도곽 속성 이름을 중복 없이 입력하세요.')
    existing={tag.upper():tag for tag in choices[block]}
    # Match the DXF's actual spelling when an attribute has a different case.
    tags=[existing.get(tag.upper(),tag) for tag in tags]
    profile.update(width=w,height=h,frame=[a,b,c,d],north_scale=s,tags=tags)


def configure(cfg,profile):
    sh=cfg['sheet']
    if not profile['template']:
        if sh.get('block')==BUILTIN:
            # Old profiles can still contain inserts outside the sheet.
            sh.update(side_blocks=[],side_dy=0)
            if sh.get('north_at')==[23,25]:
                sh['north_at']=[36.,36.]
        return cfg
    k=profile['factor']
    title=profile['block']
    name=WRAP if title==SPACE else title
    blocks=[n for n in (title,profile['north'],profile['logo_block'] if profile['logo'] else '') if n and n!=SPACE]
    sh.update(block=name,north_block=profile['north'],north_scale=profile['north_scale']*1000*k,
              north_at=[min(30.,(profile['frame'][2]-profile['frame'][0])*k*.15),
                        min(30.,(profile['frame'][3]-profile['frame'][1])*k*.15)],
              side_blocks=[],import_blocks=blocks,w_mm=profile['width']*k,h_mm=profile['height']*k,
              summary_at=[profile['width']*k+22.,profile['height']*k*.16],
              frame_mm=[x*k for x in profile['frame']],layout_factor=k,
              logo_block=profile['logo_block'],logo_file=profile['logo'],wrap_space=title==SPACE,
              tag_map=dict(zip(TAGS,profile['tags'])))
    if title==BUILTIN and profile['north']==NORTH and k==1 and (profile['width'],profile['height'])==(840.,594.):
        sh.update(north_at=[36.,36.])
    return cfg


def attributes(sheet,values):
    mapping=sheet.get('tag_map',{})
    return {mapping.get(tag,tag):val for tag,val in values.items() if mapping.get(tag,tag)}


def builtin(doc,cfg):
    from .sample_sheet import create
    return create(doc)


def sample():
    """Create a reusable sheet without loading a profile or a user DXF."""
    from datetime import datetime
    import ezdxf
    import yaml
    from . import draw, preferences
    folder=preferences.directory()/'미리보기'
    folder.mkdir(exist_ok=True,parents=True)
    path=folder/('샘플_도곽_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.dxf')
    cfg=yaml.safe_load((preferences.ROOT/'config/default.yaml').read_text('utf8'))
    # No drawing settings, logos or private template tables are copied.
    doc=ezdxf.new('R2010',units=4)
    builtin(doc,cfg)
    sh=cfg['sheet']
    msp=doc.modelspace()
    frame=msp.add_blockref(BUILTIN,(0.,0.))
    frame.add_auto_attribs(dict(PROJECT='사업명',DWGTITLE='지적도',SCALE='1/500',PAGE='01'))
    dx,dy=sh['north_at']
    left,_,_,top=sh['frame_mm']
    msp.add_blockref(NORTH,(left+dx,top-dy))
    doc.set_modelspace_vport(680,(420,297))
    doc.saveas(path)
    check=ezdxf.readfile(path)
    audit=check.audit()
    if audit.has_errors or audit.has_fixes or check.units!=4 or len(check.modelspace())!=2 or {
            ref.dxf.name for ref in check.modelspace().query('INSERT')}!={BUILTIN,NORTH}:
        raise ValueError('샘플 도곽의 DXF 재열기 검사를 통과하지 못했습니다.')
    return path


def apply(doc,cfg,source=None):
    from . import draw
    sh=cfg['sheet']
    if not source:
        return builtin(doc,cfg)
    if not Path(source).is_file():
        raise ValueError('선택한 도곽을 찾을 수 없습니다. 데이터 설정에서 파일을 다시 선택하세요.')
    names=draw.import_sheet_blocks(source,doc,sh['import_blocks'])
    if sh.get('wrap_space'):
        import ezdxf
        from ezdxf.addons import Importer
        src=ezdxf.readfile(source)
        target=doc.blocks.new(WRAP)
        imp=Importer(src,doc)
        imp.import_entities(src.modelspace(),target_layout=target)
        imp.finalize()
        if not len(target):
            raise ValueError('모델 공간에 가져올 수 있는 도곽 형상이 없습니다.')
        names.append(WRAP)
    for name in (sh['block'],sh.get('north_block')):
        if name and name not in doc.blocks:
            raise ValueError('선택한 도곽 또는 방위표 블록이 없습니다.')
    if sh.get('logo_file'):
        from . import logo
        if not logo.replace_block(doc,sh['logo_block'],sh['logo_file'],skip_rgb=sh.get('logo_skip_rgb',[])):
            raise ValueError('로고 교체 실패 · PDF 호환 AI 도형과 DXF 로고 블록을 확인하세요.')
    return names


def proof(profile):
    import ezdxf
    import yaml
    from . import draw,preferences
    folder=preferences.directory()/'미리보기'
    folder.mkdir(exist_ok=True,parents=True)
    from datetime import datetime
    path=folder/('도곽_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.dxf')
    cfg=configure(yaml.safe_load((preferences.ROOT/'config/default.yaml').read_text('utf8')),profile)
    doc=draw.new_doc(cfg)
    apply(doc,cfg,profile['template'])
    doc.blocks.new('JIJEOK_MAP').add_circle((0.,0.),30.)
    from shapely.geometry import box
    draw.place_sheet(doc,cfg,box(-5,-5,5,5),1,0,(0,0),
                     dict(zip(TAGS,['SAMPLE','지적도','1/500','01'])),[],(0,0))
    doc.saveas(path)
    audit=ezdxf.readfile(path).audit()
    if audit.has_errors:
        raise ValueError('도곽 DXF를 다시 열어 오류를 발견했습니다.')
    return path
