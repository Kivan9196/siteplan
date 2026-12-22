"""Local orthophoto QA and an independent, display-only online comparison."""
import csv
import io
import json
import os
from pathlib import Path
import queue
import threading

import numpy as np
from PIL import Image,ImageDraw


def match(gray,valid,xy,step,margin):
    """Score painted vs adjacent unpainted pixels at offsets up to margin pixels.
    Reject featureless or repetitive matches. A score never edits the model.
    """
    from scipy.signal import fftconvolve
    from scipy.ndimage import binary_dilation
    if len(xy)<4:
        return ['막대 부족',None,None,None]
    image=Image.new('1',(gray.shape[1],gray.shape[0]))
    pen=ImageDraw.Draw(image)
    for bar in xy:
        pen.polygon([tuple(p) for p in bar],fill=1)
    mask=np.asarray(image)[margin:-margin,margin:-margin]
    support=binary_dilation(mask,iterations=max(1,round(.75/step)))
    if not mask.any() or not (support & ~mask).any():
        return ['자료 부족',None,None,None]
    def correlate(arr,kernel):
        return fftconvolve(arr,kernel[::-1,::-1],mode='valid')
    n=int(support.sum())
    base=mask.astype(float)-mask.sum()/n*support
    energy=np.sum(base**2)
    s=correlate(gray,support)
    var=correlate(gray**2,support)-s*s/n
    keep=(correlate(valid.astype(float),support)>n-.5)&(var>n*8**2)
    if not keep.any():
        return ['피복 또는 명암 부족',None,None,None]
    score=np.where(keep,correlate(gray,base)/np.sqrt(np.maximum(var*energy,.001)),-1.)
    j,i=np.unravel_index(score.argmax(),score.shape)
    value=round(float(score[j,i]),3)
    yy,xx=np.indices(score.shape)
    others=score[np.hypot(xx-i,yy-j)*step>.55]
    if (value<.38 or (others.size and value-others.max()<.045)
            or abs(i-margin)==margin or abs(j-margin)==margin):
        return ['재검토 · 모호한 일치',None,None,value]
    return ['영상 대조 후보',round((i-margin)*step,2),round((margin-j)*step,2),value]


def measure(src,world):
    from rasterio.transform import from_origin
    from rasterio.enums import Resampling
    from rasterio.warp import calculate_default_transform,transform_bounds
    from rasterio.vrt import WarpedVRT
    if src.count<3 or not src.crs or any(t!='uint8' for t in src.dtypes[:3]):
        return
    x,y=world.mean(axis=(0,1))
    w,s,e,n=transform_bounds(src.crs,5186,*src.bounds)
    if not w<x<e or not s<y<n:
        return
    affine,_,_=calculate_default_transform(src.crs,5186,src.width,src.height,*src.bounds)
    if abs(affine.a)>.35:
        return ['해상도 부족',None,None,None]
    step=.12
    margin=22
    left,bottom=world.min(axis=(0,1))-(margin+10)*step
    right,top=world.max(axis=(0,1))+(margin+10)*step
    width,height=int(np.ceil((right-left)/step)),int(np.ceil((top-bottom)/step))
    if max(width,height)>1000:
        return ['범위 과대',None,None,None]
    with WarpedVRT(src,crs='EPSG:5186',width=width,height=height,
                   transform=from_origin(left,top,step,step),resampling=Resampling.bilinear,
                   add_alpha=not any(c.name=='alpha' for c in src.colorinterp)) as grid:
        gray=grid.read([1,2,3]).mean(axis=0)
        valid=grid.dataset_mask()>0
    return match(gray,valid,(world-[left,top])/[step,-step],step,margin)


def compare(folder,data):
    from .ortho import sources
    bars=data['streets'].get('bars_xy',{})
    files=sources(folder.parent.parent/'정사영상')
    if not files or not bars:
        return '정사영상 수치 대조 미실시 · 작업별 정사영상 폴더의 RGB GeoTIFF와 생성 막대 필요'
    import rasterio
    table={key:['겹치는 RGB 영상 없음',None,None,None] for key in bars}
    for path in files:
        try:
            with rasterio.open(path) as src:
                for key,group in bars.items():
                    answer=measure(src,np.asarray(group)+data['origin'][:2])
                    if answer and (table[key][1] is None or (answer[1] is not None and answer[3]>table[key][3])):
                        table[key]=answer
        except rasterio.errors.RasterioError:
            continue
    with (folder/'항공사진위치검토.csv').open('w',encoding='utf-8-sig',newline='') as fp:
        out=csv.writer(fp)
        out.writerow(['횡단보도 원본ID','비교 결과','영상 기준 동쪽 이동m','북쪽 이동m','상관계수'])
        for key,row in table.items():
            out.writerow([key,*row])
    matched=sum(row[1] is not None for row in table.values())
    return f'로컬 정사영상 대조 후보 {matched}/{len(table)} · 항공사진위치검토.csv · 자동 이동하지 않음'


def online(center,span=90):
    from jijeokdo import aerial,vworld
    # Use camera coordinates only. The tile layer stays in RAM for visual inspection.
    buffer=io.BytesIO()
    half=span*500
    res=aerial.frame_image(buffer,(-half,-half,half,half),(0,0),0,center,
                           vworld._key(),os.environ['VWORLD_DOMAIN'],res_m=span/640,log=lambda *_:None)
    if res[4]:
        raise ValueError('영상 타일 일부 미수신')
    return Image.open(buffer).convert('RGB').resize((640,640))


def overlay(image,center,bars,origin,active,span=90):
    pixels=image.copy()
    pen=ImageDraw.Draw(pixels)
    scale=image.width/span
    for key,group in bars.items():
        xy=(np.asarray(group)+origin[:2]-center)*[scale,-scale]+image.width/2
        for poly in xy:
            if poly.min()<-2500 or poly.max()>image.width+2500:
                continue
            pen.line([tuple(p) for p in poly]+[tuple(poly[0])],fill='#ff8025' if key==active else '#00f1ed',width=1)
    return pixels


def viewer(parent,folder):
    from jijeokdo.disclosure import permit
    if not permit(parent,'imagery'):
        return
    import tkinter as tk
    from tkinter import ttk
    from PIL import ImageTk
    data=json.loads((folder/'model.json').read_text(encoding='utf8'))
    st=data['streets']
    window=tk.Toplevel(parent)
    window.title('지적도 및 대지 생성 · 항공사진과 횡단보도 비교')
    bar=ttk.Frame(window,padding=5)
    bar.pack(fill='x')
    rows=st['crossing_audit']
    select=ttk.Combobox(bar,state='readonly',width=30,values=[r[0]+' · '+r[-1] for r in rows])
    select.current(0)
    select.pack(side='left')
    show=tk.BooleanVar(value=True)
    panel=ttk.Label(window)
    panel.pack()
    status=ttk.Label(window,text='브이월드 항공영상 · 국토교통부 · 화면 확인용')
    status.pack()
    frames={}
    result=queue.Queue()
    def draw():
        index=select.current()
        if index not in frames:
            return
        frame=frames[index]
        k,a,b=rows[index][:3]
        if show.get():
            frame=overlay(frame,[a,b],st['bars_xy'],data['origin'],k)
        panel.image=ImageTk.PhotoImage(frame,master=window)
        panel.configure(image=panel.image)
        status.configure(text='국토교통부 브이월드 · 주황은 선택 항목, 청록은 주변 생성 도색 · 영상 저장 안 함')
    def load(*_):
        i=select.current()
        if i in frames:
            draw()
            return
        panel.configure(image='')
        status.configure(text='항공영상 조회 중…')
        def worker():
            try:
                result.put((i,online(rows[i][1:3])))
            except Exception:
                result.put((i,None))
        threading.Thread(target=worker,daemon=True).start()
    def poll():
        try:
            i,im=result.get_nowait()
            if im is not None:
                if len(frames)>=6:
                    frames.pop(next(iter(frames)))
                frames[i]=im
                if select.current()==i:
                    draw()
            elif select.current()==i:
                status.configure(text='항공영상 조회 실패 · 브이월드 연결을 확인하세요.')
        except queue.Empty:
            pass
        window.after(120,poll)
    def step(n):
        select.current((select.current()+n)%len(rows))
        load()
    ttk.Button(bar,text='이전',width=5,command=lambda:step(-1)).pack(side='left')
    ttk.Button(bar,text='다음',width=5,command=lambda:step(1)).pack(side='left')
    ttk.Checkbutton(bar,text='도색 겹쳐 보기',variable=show,command=draw).pack(side='left',padx=10)
    select.bind('<<ComboboxSelected>>',load)
    load()
    poll()
