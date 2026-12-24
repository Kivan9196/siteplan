"""Static DIB pictures in CAD model space, using private Windows structured storage.

No clipboard, COM connection to CAD or external file link. Only our own generated
aerial and view images enter this writer. OLE2FRAME geometry follows the Autodesk
DXF reference and the 128-byte model-space layout used by GstarCAD 2020.
"""
import ctypes as ct
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from uuid import UUID

from ezdxf.lldxf.tags import Tags
from ezdxf.lldxf.types import dxftag
from PIL import Image

STATIC_DIB = UUID('00000316-0000-0000-c000-000000000046').bytes_le
CFB = bytes.fromhex('d0cf11e0a1b11ae1')
PTR, DWORD = ct.c_void_p, ct.c_uint32


def _invoke(obj, index, types=(), args=()):
    table = ct.cast(obj,ct.POINTER(ct.POINTER(PTR))).contents
    method = ct.WINFUNCTYPE(ct.c_long,PTR,*types)(table[index])
    hr = method(obj,*args)
    if hr < 0:
        raise OSError(f'OLE 저장 오류 {hr & 0xffffffff:08X}')


def _storage(path, bmp):
    """Create only static bitmap data streams. No native document or moniker."""
    make = ct.OleDLL('ole32').StgCreateDocfile
    make.argtypes = [ct.c_wchar_p,DWORD,DWORD,ct.POINTER(PTR)]
    storage = PTR()
    make(str(path),0x12,0,ct.byref(storage))  # new, read/write, exclusive
    try:
        _invoke(storage,15,(PTR,),(STATIC_DIB,))  # IStorage::SetClass
        desc = b'Picture (Device Independent Bitmap)\0'
        prog = b'StaticDib\0'
        comp = (struct.pack('<III',0xfffe0001,0xa03,0xffffffff)+STATIC_DIB+
                struct.pack('<I',len(desc))+desc+struct.pack('<III',0xffffffff,8,len(prog))+
                prog+struct.pack('<4I',0x71b239f4,0,0,0))
        for name,data in (('\x01Ole',struct.pack('<5I',0x02000001,0,0,0,0)),
                          ('\x01CompObj',comp),('CONTENTS',bmp)):
            stream = PTR()
            _invoke(storage,3,(ct.c_wchar_p,DWORD,DWORD,DWORD,ct.POINTER(PTR)),
                    (name,0x12,0,0,ct.byref(stream)))
            try:
                wrote = DWORD()
                _invoke(stream,4,(PTR,DWORD,ct.POINTER(DWORD)),(data,len(data),ct.byref(wrote)))
                if wrote.value != len(data):
                    raise OSError('OLE 그림 일부만 기록했습니다.')
            finally:
                _invoke(stream,2)
        _invoke(storage,9,(DWORD,),(0,))
    finally:
        _invoke(storage,2)
    raw = path.read_bytes()
    if not raw.startswith(CFB) or len(raw)<len(bmp) or STATIC_DIB not in raw:
        raise ValueError('OLE 저장 형식 오류')
    return raw


def bitmap(im):
    width,height = im.size
    pixels = im.convert('RGBA').tobytes('raw','BGRA',0,-1)
    return (struct.pack('<2sIII',b'BM',len(pixels)+66,0,66)+
            struct.pack('<IiiHHIIii5I',40,width,height,1,32,3,len(pixels),3780,3780,
                        0,0,0xff0000,0xff00,0xff)+pixels)


def payload(im,box,number):
    x0,y0,x1,y1 = box
    if not (x1>x0 and y1>y0 and all(map(math.isfinite,box))):
        raise ValueError('그림 좌표 범위를 확인하세요.')
    with TemporaryDirectory(prefix='siteplan-picture-') as folder:
        blob = _storage(Path(folder)/'picture.stg',bitmap(im))
    # OLE upper-left, upper-right, lower-right, lower-left, then HIMETRIC extent.
    return struct.pack('<H12d2H4IH2I',0x5580,x0,y1,0,x1,y1,0,x1,y0,0,x0,y0,0,
                       round(im.width*100000/3780),round(im.height*100000/3780),
                       1,256,number,1,0,1,len(blob))+blob


def tiles(path,box,max_px=2400,tile_px=1200):
    with Image.open(path) as src:
        im = src.convert('RGB')
    if max_px:
        im.thumbnail((max_px,max_px),Image.Resampling.LANCZOS)
    w,h = im.size
    x0,y0,x1,y1 = box
    sx,sy = (x1-x0)/w,(y1-y0)/h
    # Large OLE objects can turn white on reopening in GstarCAD 2020.
    side = min(1200,max(1,int(tile_px)))
    nx,ny = math.ceil(w/side),math.ceil(h/side)
    for j in range(ny):
        a,b = j*h//ny,(j+1)*h//ny
        for i in range(nx):
            l,r = i*w//nx,(i+1)*w//nx
            yield im.crop((l,a,r,b)),(x0+l*sx,y1-b*sy,x0+r*sx,y1-a*sy)


def insert(doc,items,tile_px=1200):
    """Insert all pictures or roll back all created frames. Return the new frames."""
    m = doc.modelspace()
    made = []
    start = len(m.query('OLE2FRAME'))+1
    try:
        for item in items:
            for im,rect in tiles(item['path'],item['box'],item['max_px'],tile_px):
                raw = payload(im,rect,start+len(made))
                x0,y0,x1,y1 = rect
                ole = m.new_entity('OLE2FRAME',dxfattribs={'layer':item['layer']})
                made.append(ole)
                t = Tags(dxftag(k,v) for k,v in [
                    (100,'AcDbOle2Frame'),(70,2),(3,'Picture (Device Independent Bitmap)'),
                    (10,(x0,y1,0)),(11,(x1,y0,0)),(71,3),(72,0),(73,2),(90,len(raw))])
                t.extend(dxftag(310,raw[i:i+127]) for i in range(0,len(raw),127))
                t.append(dxftag(1,'OLE'))
                ole.acdb_ole2frame = t
        if not made:
            raise ValueError('내장할 그림이 없습니다.')
        # Give OLEs the earliest redraw order, underneath parcel and contour linework.
        order = dict(m.get_redraw_order())
        order.update((obj.dxf.handle,'1') for obj in made)
        m.set_redraw_order(order)
    except Exception:
        for obj in made:
            m.delete_entity(obj)
        raise
    return made
