# -*- coding: utf-8 -*-
"""DWG 의 그림을 DWG 안에 넣는다(OLE). DWG 하나만 보내도 항공사진·3D 가 보이게.

DWG 의 IMAGE 는 형식상 언제나 바깥 파일을 가리킨다. 그림을 파일 안에 넣는 방법은 OLE 뿐이고, 파이썬으로는
그 개체를 만들 수 없어 GstarCAD 를 COM 으로 열어 붙여넣는다(embed_images.ps1). 2026-10-29 GstarCAD 2020
에서 붙여넣은 그림이 AcDbOle2Frame 으로 들어가고 폭·삽입점을 코드로 바꿀 수 있음을 확인했다.
그림은 DWG 에 원본 크기 그대로(무압축 비트맵) 들어가므로 미리 줄인다.
GstarCAD 가 이미 떠 있으면 사용자가 작업 중일 수 있어 건너뛴다(그 창의 도면에 끼어들지 않는다).
"""
import json, os, re, subprocess, tempfile, shutil
from . import cad_versions

PS1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'embed_images.ps1')


def gstarcad_selected():
    """Run Gcad.Application only if its registered server is the selected executable."""
    selected = cad_versions.resolve()
    if not selected or selected['product'] != 'GstarCAD':
        return False
    try:
        import winreg
        root = winreg.HKEY_CLASSES_ROOT
        clsid = winreg.QueryValue(root, r'Gcad.Application\CLSID')
        command = winreg.QueryValue(root, rf'CLSID\{clsid}\LocalServer32')
        match = re.match(r'^\s*"?([^"]+?\\gcad\.exe)"?(?:\s|$)', os.path.expandvars(command), re.I)
        return bool(match and os.path.samefile(match[1], selected['path']))
    except (ImportError, OSError, ValueError):
        return False


from .preferences import public_env


def gstarcad_running():
    try:
        result = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq gcad.exe', '/NH'],
                                env=public_env(), capture_output=True, timeout=20)
        return result.returncode != 0 or b'gcad.exe' in result.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return True


def run(dwg, items, log=print, timeout=900, tile_px=1200):
    """items: [{'path', 'box': (x0,y0,x1,y1), 'layer', 'max_px'}]. 돌려주는 것: 넣은 개수(실패면 0)."""
    if not items:
        return 0
    if not gstarcad_selected():
        log("그림 내장은 자동화가 등록된 GstarCAD를 선택한 경우에만 지원합니다. 그림은 DWG 옆 파일로 연결됩니다.")
        return 0
    if gstarcad_running():
        log("그림 넣기: GstarCAD 가 열려 있어 건너뜀 — 닫고 다시 만들면 DWG 안에 들어간다. "
            "지금은 그림이 DWG 옆 파일로 연결돼 있다")
        return 0
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix='jijeokdo_ole_')
    copy = None
    try:
        lst = []
        for i, it in enumerate(items):
            im = Image.open(it['path']).convert('RGB')
            mp = it.get('max_px', 0) or 0            # 0 = 원본 화소 그대로(도면에서의 크기는 상자가 정한다)
            k = min(1.0, mp / max(im.size)) if mp > 0 else 1.0
            if k < 1.0:
                im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))), Image.LANCZOS)
            # GstarCAD 2020 은 큰 OLE 그림(2400×2400)을 저장한 뒤 다시 열면 하얗게 그린다(1200×1200 은 정상,
            # 2026-10-29 확인). 그래서 tile_px 이하 조각으로 나눠 넣는다 — 화질은 그대로.
            W, H = im.size
            nx, ny = -(-W // tile_px), -(-H // tile_px)
            x0, y0, x1, y1 = it['box']
            sx, sy = (x1 - x0) / W, (y1 - y0) / H
            for cy in range(ny):
                for cx in range(nx):
                    a0, a1 = cx * W // nx, (cx + 1) * W // nx
                    b0, b1 = cy * H // ny, (cy + 1) * H // ny          # 그림 위쪽부터
                    p = os.path.join(tmp, f'{i:02d}_{cy}{cx}.png')
                    im.crop((a0, b0, a1, b1)).save(p)
                    lst.append({'path': p, 'x': x0 + a0 * sx, 'y': y1 - b1 * sy, 'w': (a1 - a0) * sx,
                                'layer': it.get('layer', '0')})
        jl = os.path.join(tmp, 'list.json')
        with open(jl, 'w', encoding='utf-8') as f:
            json.dump(lst, f, ensure_ascii=False)
        # GstarCAD Save may apply its own default format. Use a sibling copy for
        # relative IMAGE paths, and publish only after confirming its header.
        with open(dwg, 'rb') as f:
            header = f.read(6)
        if header.decode('ascii', 'replace') not in cad_versions.FORMATS.values():
            log('그림 내장 전 DWG 버전을 확인하지 못했습니다. 기존 도면을 유지합니다.')
            return 0
        fd, copy = tempfile.mkstemp(prefix='_ole_', suffix='.dwg', dir=os.path.dirname(os.path.abspath(dwg)))
        os.close(fd)
        shutil.copyfile(dwg, copy)
        log(f"그림 넣기: GstarCAD 로 {len(items)}장({len(lst)}조각)을 DWG 안에 넣는 중… (창은 뜨지 않는다, 클립보드를 잠깐 쓴다)")
        shell = os.path.join(os.environ['SystemRoot'],'System32','WindowsPowerShell','v1.0','powershell.exe')
        p = subprocess.run([shell, '-STA', '-NoProfile', '-NonInteractive', '-File', PS1,
                            '-dwg', copy, '-list', jl], env=public_env(), capture_output=True, timeout=timeout)
        if p.returncode:
            log('그림 내장 실패 · PowerShell 실행 정책과 GstarCAD 등록을 확인하세요. '
                '차단된 경우 정책을 바꾸지 말고 외부 참조를 사용하세요.')
            return 0
        out = (p.stdout or b'').decode('utf-8', 'replace') + (p.stderr or b'').decode('cp949', 'replace')
        n = sum(1 for l in out.splitlines() if l.startswith('넣음'))
        for l in out.splitlines():
            if l.strip() and not l.startswith('넣음'):
                log('  ' + l.strip()[:200])
        ok = p.returncode == 0 and '저장 완료' in out and n == len(lst)
        if ok:
            with open(copy, 'rb') as f:
                if f.read(6) != header:
                    log('그림 내장 중 CAD가 도면 버전을 변경했습니다. 선택한 버전의 외부 그림 연결 도면을 유지합니다.')
                    return 0
            os.replace(copy, dwg)
        log(f"그림 넣기: {n}/{len(lst)}조각" + (" — DWG 하나만 보내도 보인다" if ok else " — 일부 실패, 위 메시지 확인"))
        return n if ok else 0
    except subprocess.TimeoutExpired:
        log("그림 넣기: 시간이 너무 걸려 멈춤")
        return 0
    except OSError:
        log("그림 내장 사본을 처리할 수 없습니다. 기존 도면을 유지합니다.")
        return 0
    finally:
        if copy:
            for name in (copy, os.path.splitext(copy)[0] + '.bak'):
                try:
                    os.remove(name)
                except OSError:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


def items_from_dxf(dxf, cfg):
    """결과 DXF 의 그림(IMAGE)으로 넣을 목록을 만든다. 그림 파일은 DXF 옆에 있어야 한다."""
    import ezdxf
    e_ = cfg.get('embed') or {}
    L = cfg.get('layer_names') or {}
    d = ezdxf.readfile(dxf)
    out = []
    for im in d.modelspace().query('IMAGE'):
        fn = im.image_def.dxf.filename
        # Only images supplied beside the generated DXF are eligible.
        folder = os.path.realpath(os.path.dirname(os.path.abspath(dxf)))
        path = os.path.join(folder,fn)
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) != os.path.normcase(folder):
            raise ValueError('그림 내장은 결과 DXF와 같은 폴더의 파일만 지원합니다.')
        if os.path.normcase(os.path.dirname(os.path.realpath(path))) != os.path.normcase(folder):
            raise ValueError('결과 폴더 바깥의 연결된 그림은 가져오지 않습니다.')
        if not os.path.isfile(path):
            continue
        w = im.dxf.u_pixel[0] * im.dxf.image_size[0]
        h = im.dxf.v_pixel[1] * im.dxf.image_size[1]
        x, y = im.dxf.insert.x, im.dxf.insert.y
        aerial = im.dxf.layer == L.get('aerial', '항공사진')
        out.append({'path': path, 'box': (x, y, x + w, y + h), 'layer': im.dxf.layer,
                    'max_px': e_.get('aerial_px', 2400) if aerial else e_.get('shot3d_px', 1200)})
    return out


def embed_output(dxf, dwg, cfg, log=print):
    """build 결과(같은 이름의 DXF·DWG)에서 그림을 DWG 안에 넣는다. DWG 는 DXF 에서 다시 만든 뒤 넣는다
    (이미 넣은 DWG 에 또 넣지 않게)."""
    items = items_from_dxf(dxf, cfg)
    if not items:
        log("그림 넣기: 넣을 그림이 없습니다")
        return 0
    return run(dwg, items, log=log, tile_px=(cfg.get('embed') or {}).get('tile_px', 1200))
