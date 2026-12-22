# coding: utf-8
"""Rhino / RunPythonScript (IronPython). One modeless window per site."""
from __future__ import division
import json
import math
import os
import shutil
import tempfile
import time
import traceback

import clr
clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Drawing')
import System
import System.Drawing as D
import System.Windows.Forms as F
import Rhino
import scriptcontext as sc

ROLES = (u'01_현황지형',u'04_사업대지',u'05_대지내 기존건물')
OUTSIDE = u'12_계획용 주변 현황'
PLAN = (u'31_계획 평탄면',u'32_계획 사면',u'33_계획 옹벽',u'34_계획 경계 수직 단차')
GREEN = D.Color.FromArgb(13,103,98)
INK = D.Color.FromArgb(31,50,65)
MUTED = D.Color.FromArgb(78,99,114)
PALE = D.Color.FromArgb(239,245,245)


def _layer(doc,name):
    return doc.Layers.FindName(name)


def _marked(doc, names):
    for name in names:
        layer = _layer(doc,name)
        if layer is not None:
            for item in doc.Objects.FindByLayer(layer) or []:
                if item.Attributes.GetUserString('siteplan.plan') in ('surface','outer'):
                    yield item


def _material(doc,source,a):
    if source.GetBitmapTexture() is not None:
        for obj in doc.Objects.FindByLayer(_layer(doc,ROLES[0])) or []:
            if isinstance(obj.Geometry,Rhino.Geometry.Mesh) and obj.Attributes.MaterialIndex>=0:
                return obj.Attributes.MaterialIndex
        raise ValueError(u'현황 지형의 지도 재질을 확인하세요.')
    key = 'siteplan_grade_'+str(a.ObjectColor.ToArgb())
    for m in doc.Materials:
        if not m.IsDeleted and m.Name==key:
            return m.MaterialIndex
    mat = Rhino.DocObjects.Material()
    mat.Name,mat.DiffuseColor = key,a.ObjectColor
    index = doc.Materials.Add(mat)
    if index<0:
        raise ValueError(u'계획 재질 등록 오류')
    return index


def _display(doc, incoming, summary):
    """Swap only marked plan meshes. Never rewrite a source object or the active camera."""
    planned = incoming is not None
    old = list(_marked(doc,PLAN))
    names = set(ROLES+(OUTSIDE,)+PLAN)
    active = doc.Layers.CurrentLayer
    if active.Name in names:
        raise ValueError(u'현재 레이어를 00_기본으로 변경한 뒤 다시 누르세요.')
    for name in names:
        layer = _layer(doc,name)
        if layer is not None and layer.IsLocked:
            raise ValueError(u'레이어 잠금 해제 필요 · '+name)
    if any(item.IsLocked for item in old):
        raise ValueError(u'계획 메시 잠금을 해제하세요.')
    previous = [(layer.Name,layer.IsVisible) for layer in doc.Layers if layer.Name in names and not layer.IsDeleted]
    fresh = []
    undo = doc.BeginUndoRecord(u'대지 계획')
    before = doc.Views.RedrawEnabled
    try:
        doc.Views.RedrawEnabled = False
        if planned:
            for part in incoming.Objects:
                attr = part.Attributes
                name = incoming.AllLayers.FindIndex(attr.LayerIndex).Name
                geo = part.Geometry
                if name not in PLAN+(OUTSIDE,) or not isinstance(geo,Rhino.Geometry.Mesh) or not geo.IsValid:
                    raise ValueError(u'계획 형상 검사 실패')
                layer = _layer(doc,name)
                ix = doc.Layers.Add(name,attr.ObjectColor) if layer is None else layer.Index
                if ix<0:
                    raise ValueError(u'계획 레이어 오류')
                new = Rhino.DocObjects.ObjectAttributes()
                new.LayerIndex,new.Name = ix,attr.Name
                new.SetUserString('siteplan.plan','outer' if name==OUTSIDE else 'surface')
                new.ObjectColor,new.ColorSource = attr.ObjectColor,attr.ColorSource
                new.MaterialSource = Rhino.DocObjects.ObjectMaterialSource.MaterialFromObject
                new.MaterialIndex = _material(doc,incoming.AllMaterials.FindIndex(attr.MaterialIndex),attr)
                uid = doc.Objects.AddMesh(geo,new)
                if uid==System.Guid.Empty:
                    raise ValueError(u'계획 메시 작성 오류')
                fresh.append(uid)
            if not fresh:
                raise ValueError(u'계획면이 비어 있습니다.')
        for name in names:
            layer = _layer(doc,name)
            if layer is not None:
                visible = (not planned) if name in ROLES else planned
                if layer.IsVisible!=visible:
                    layer.IsVisible = visible
                    if _layer(doc,name).IsVisible!=visible:
                        doc.Layers.Modify(layer,layer.Index,True)
                    if _layer(doc,name).IsVisible!=visible:
                        raise ValueError(u'레이어 표시 전환 오류 · '+name)
        if planned:
            for item in old:
                if not doc.Objects.Delete(item.Id,True):
                    raise ValueError(u'기존 계획을 교체할 수 없습니다.')
        doc.Strings.SetString('siteplan','grade',json.dumps(summary,ensure_ascii=False) if summary else '')
        doc.Modified = True
    except:
        for uid in fresh:
            doc.Objects.Delete(uid,True)
        for name,visible in previous:
            layer = _layer(doc,name)
            if layer is not None and layer.IsVisible!=visible:
                layer.IsVisible = visible
                doc.Layers.Modify(layer,layer.Index,True)
        raise
    finally:
        if undo:
            doc.EndUndoRecord(undo)
        doc.Views.RedrawEnabled = before
        doc.Views.Redraw()


class Planner(F.Form):
    def __init__(self,doc):
        self.doc = doc
        self.key = 'siteplan.plan.'+str(doc.RuntimeSerialNumber)
        self.source = os.environ['SITEPLAN_R8_FILE']
        self.root = os.environ['SITEPLAN_R8_ROOT']
        self.exe = os.environ['SITEPLAN_R8_PY']
        self.model = doc.Strings.GetValue('siteplan','modelSHA256')
        self.ground = doc.Strings.GetValue('siteplan','groundSHA256')
        self.job = None
        self.delay = None
        self.action = None
        self.current = None
        self.ready = False
        self.result = None
        self.entry = {}
        self.Text = u'지적도 및 대지 생성  |  대지 계획 · Rhino {0}'.format(Rhino.RhinoApp.Version.Major)
        self.FormBorderStyle = F.FormBorderStyle.FixedToolWindow
        self.AutoScaleMode = F.AutoScaleMode.Dpi
        self.ShowInTaskbar = False
        self.BackColor = D.Color.White
        self.Font = D.Font('Malgun Gothic',9)
        self.evidence = None
        self.ClientSize = D.Size(380,620)
        self.StartPosition = F.FormStartPosition.Manual
        bounds = F.Screen.FromHandle(Rhino.RhinoApp.MainWindowHandle()).WorkingArea
        self.Location = D.Point(max(bounds.X,bounds.Right-self.Width-36),bounds.Y+64)
        self.label(u'계획고   EL (m)',16,12,210,26,12,INK)
        self.mode = F.ComboBox()
        self.mode.DropDownStyle = F.ComboBoxStyle.DropDownList
        self.mode.Items.Add(u'수직 경계 · 옹벽')
        self.mode.SelectedIndex = 0
        self.place(self.mode,212,12,152,26)
        self.level = F.TextBox()
        self.level.Font = D.Font('Malgun Gothic',12,D.FontStyle.Bold)
        self.level.TextAlign = F.HorizontalAlignment.Center
        self.place(self.level,16,48,110,32)
        self.changes = [self.button(title,134+i*58,47,55,32,lambda s,e,v=delta:self.bump(v))
                        for i,(title,delta) in enumerate([('-0.5',-.5),('-0.1',-.1),('+0.1',.1),('+0.5',.5)])]
        self.balance = self.button(u'균형고',16,88,126,31,self.equal)
        self.apply = self.button(u'계획고 적용',148,88,105,31,self.apply_now,True)
        self.reset = self.button(u'현황 복귀',259,88,105,31,self.reset_now)
        self.totals = self.label(u'대지 데이터를 확인하고 있습니다.',16,130,348,74,10,GREEN)
        self.totals.BackColor = PALE
        self.totals.Padding = F.Padding(8,4,4,2)
        self.bands = self.label('',16,209,348,42,9,MUTED)
        self.save = self.button(u'계획안 3DM 사본 저장',16,255,348,33,self.save_copy,True)
        self.label(u'자동 보정  ·  같은 표현의 중복 도색',16,302,350,25,10,INK)
        self.counts = self.label('',16,328,348,25,9,MUTED)
        self.correct = self.button(u'1회 보정 사본 만들기',16,355,184,32,self.correct_copy)
        self.restore = self.button(u'보정 전 사본 복원',206,355,158,32,self.restore_copy)
        self.label(u'사본은 저장된 대지 데이터로 만듭니다.\nRhino에서 추가한 편집은 다른 이름으로 저장하세요.',16,396,350,41,9,MUTED)
        self.status = self.label('',16,441,350,43,9,GREEN)
        self.show_result = self.button(u'저장 폴더 열기',16,487,184,30,self.browse)
        self.open_result = self.button(u'새 사본 열기',206,487,158,30,self.open_copy,True)
        self.colors = self.button(u'신뢰도 색상',16,521,110,30,lambda s,e:self.show_evidence('colors'))
        self.estimates = self.button(u'추정 숨김',132,521,110,30,lambda s,e:self.show_evidence('hide'))
        self.normal = self.button(u'표시 복원',248,521,116,30,lambda s,e:self.show_evidence(None))
        self.label(u'녹색 등록  ·  파랑 보간  ·  주황 추정  ·  빨강 확인 필요',16,554,355,24,9,MUTED)
        self.only_view=self.button(u'현재 화면 밖 요소 생략',16,581,348,29,lambda s,e:self.show_evidence('view'))
        self.level.TextChanged += self.queue
        self.mode.SelectedIndexChanged += self.queue
        self.level.KeyDown += self.key_down
        self.FormClosed += self.closed
        self.FormClosing += self.closing
        self.timer = F.Timer()
        self.timer.Interval = 110
        self.timer.Tick += self.tick
        self.timer.Start()
        self.start('info')

    def place(self,control,x,y,w,h):
        control.SetBounds(x,y,w,h)
        self.Controls.Add(control)
        return control

    def label(self,text,x,y,w,h,size,color):
        lbl = F.Label()
        lbl.Text = text
        lbl.TextAlign = D.ContentAlignment.MiddleLeft
        lbl.ForeColor = color
        lbl.Font = D.Font('Malgun Gothic',size,D.FontStyle.Bold if size>=10 else D.FontStyle.Regular)
        return self.place(lbl,x,y,w,h)

    def button(self,title,x,y,w,h,fn,accent=False):
        b = F.Button()
        b.Text = title
        b.FlatStyle = F.FlatStyle.Flat
        b.FlatAppearance.BorderColor = GREEN if accent else D.Color.FromArgb(196,210,212)
        b.BackColor = GREEN if accent else D.Color.White
        b.ForeColor = D.Color.White if accent else INK
        b.Click += fn
        return self.place(b,x,y,w,h)

    def check(self):
        active = Rhino.RhinoDoc.ActiveDoc
        if (active is None or active.RuntimeSerialNumber!=self.doc.RuntimeSerialNumber or
                os.path.normcase(active.Path or '')!=os.path.normcase(self.source) or
                active.ModelUnitSystem!=Rhino.UnitSystem.Millimeters or
                active.Strings.GetValue('siteplan','modelSHA256')!=self.model):
            raise ValueError(u'처음 열었던 대지 문서와 단위를 확인하세요.')

    def clear_evidence(self):
        if self.evidence:
            self.evidence.stop()
            self.evidence=None
            if self.doc:
                self.doc.Views.Redraw()

    def show_evidence(self,mode):
        try:
            self.check()
            self.clear_evidence()
            if mode:
                import imp
                module=imp.load_source('siteplan_r8_evidence',os.path.join(self.root,'jijeokdo','site3d','rhino_evidence.py'))
                self.evidence=module.EvidenceView(self.doc,mode)
                self.evidence.Enabled=True
                self.doc.Views.Redraw()
            if mode=='view':
                self.set_status(u'화면 밖 요소를 생략합니다. 표시 복원으로 종료하세요.')
            else:
                self.set_status(u'건물은 높이, 수목과 등주는 위치, 도로는 형상 기준입니다.' if mode else u'기본 표시로 복원했습니다.')
        except Exception as exc:
            self.set_status(str(exc),True)

    def set_status(self,text,error=False):
        self.status.ForeColor = D.Color.Firebrick if error else GREEN
        self.status.Text = text
        Rhino.RhinoApp.WriteLine(u'지적도 및 대지 생성 · '+text)

    def enable(self):
        free = not self.job
        for item in [self.apply,self.balance,self.reset]+self.changes:
            item.Enabled = self.ready and free
        self.level.Enabled = self.ready and (free or self.action=='preview')
        self.mode.Enabled = self.level.Enabled and self.mode.Items.Count>1
        self.save.Enabled = free and bool(self.current) and not self.delay
        history = self.entry.get('history') or {}
        c = history.get('counts') or {}
        self.correct.Enabled = (free and not self.delay and c.get('proposed',c.get('eligible',0))>0
                                and not history.get('demoted'))
        self.restore.Enabled = free and bool(history.get('rollbackAvailable'))
        self.colors.Enabled=self.estimates.Enabled=self.normal.Enabled=free
        self.show_result.Enabled = free
        self.open_result.Enabled = free and bool(self.result)

    def set_value(self,value):
        self.level.Text = '{:.3f}'.format(value)

    def equal(self,s,e):
        self.mode.SelectedIndex = 0
        self.set_value(self.entry['grade']['balance'])
        self.start('preview','balance')

    def bump(self,delta):
        try:
            self.set_value(float(self.level.Text)+delta)
            self.apply_now(None,None)
        except ValueError:
            self.set_status(u'계획고를 숫자로 입력하세요.',True)

    def key_down(self,s,e):
        if e.KeyCode==F.Keys.Enter:
            e.SuppressKeyPress = True
            self.apply_now(s,e)

    def queue(self,s,e):
        if self.ready:
            self.delay = time.time()+.42
            self.enable()

    def apply_now(self,s,e):
        if self.job:
            self.queue(s,e)
            return
        try:
            value = float(self.level.Text)
            if math.isnan(value) or math.isinf(value):
                raise ValueError()
        except ValueError:
            self.delay = None
            self.set_status(u'계획고를 유효한 숫자로 입력하세요.',True)
            return
        self.start('preview',value)

    def reset_now(self,s,e):
        self.delay = None
        try:
            self.check()
            self.clear_evidence()
            _display(self.doc,None,None)
            self.current = None
            self.totals.Text = u'현황 지형과 사업대지 표시 중'
            self.bands.Text = ''
            self.set_status(u'현황으로 돌아왔습니다.')
        except Exception as exc:
            self.set_status(unicode(exc),True)
        self.enable()

    def save_copy(self,s,e):
        if self.current:
            self.start('save')

    def correct_copy(self,s,e):
        self.start('correct')

    def restore_copy(self,s,e):
        self.start('restore')

    def browse(self,s,e):
        System.Diagnostics.Process.Start('explorer.exe',u'/select,"'+(self.result or self.source)+u'"')

    def open_copy(self,s,e):
        if not self.result or not os.path.isfile(self.result):
            self.set_status(u'저장한 사본을 찾을 수 없습니다.',True)
            return
        pi = System.Diagnostics.ProcessStartInfo()
        pi.FileName = System.Diagnostics.Process.GetCurrentProcess().MainModule.FileName
        script = os.path.join(self.root,'jijeokdo','site3d','rhino_panel.py')
        pi.Arguments = u'/runscript="_-RunPythonScript ({0})" "{1}"'.format(script,self.result)
        pi.UseShellExecute = False
        pi.EnvironmentVariables['SITEPLAN_R8_FILE'] = self.result
        System.Diagnostics.Process.Start(pi)

    def start(self,action,value=None):
        self.clear_evidence()
        if self.job:
            return
        self.delay = None
        try:
            self.check()
            request = dict(action=action,model=self.model,ground=self.ground)
            if action=='preview':
                request.update(level=value,mode='slope' if self.mode.SelectedIndex==1 else 'wall',
                               outside=(self.doc.Strings.GetValue('siteplan','splitGround')!='1' and
                                        not any(True for _ in _marked(self.doc,(OUTSIDE,)))))
            elif action in ('save','correct') and self.current:
                request.update(level=self.current['level'],mode=self.current['mode'])
            self.work = tempfile.mkdtemp(prefix='siteplan_rhino_')
            with open(os.path.join(self.work,'request.json'),'w') as f:
                f.write(json.dumps(request))
            pi = System.Diagnostics.ProcessStartInfo()
            pi.FileName = self.exe
            pi.Arguments = '-m jijeokdo.site3d.rhino_session'
            pi.WorkingDirectory = self.root
            pi.UseShellExecute = False
            pi.CreateNoWindow = True
            pi.EnvironmentVariables['SITEPLAN_R8_JOB'] = self.work
            pi.EnvironmentVariables['SITEPLAN_R8_HOST'] = System.Diagnostics.Process.GetCurrentProcess().MainModule.FileName
            self.action = action
            self.job = System.Diagnostics.Process.Start(pi)
            self.set_status(u'계산 중…' if action in ('info','preview') else u'사본 생성 및 재열기 검사 중…')
        except Exception as exc:
            self.set_status(unicode(exc),True)
        self.enable()

    def tick(self,s,e):
        if not self.job:
            if self.delay and time.time()>=self.delay:
                self.apply_now(s,e)
            return
        if not self.job.HasExited:
            return
        self.job.Dispose()
        self.job = None
        action = self.action
        self.action = None
        try:
            self.check()
            if self.delay and action=='preview':
                return
            with open(os.path.join(self.work,'response.json')) as f:
                output = json.load(f)
            if 'error' in output:
                raise ValueError(output['error'])
            if action=='info':
                self.initial(output)
            elif action=='preview':
                source = Rhino.FileIO.File3dm.Read(os.path.join(self.work,'plan.3dm'))
                if not source:
                    raise ValueError(u'계획 메시를 읽지 못했습니다.')
                try:
                    _display(self.doc,source,output['grade'])
                finally:
                    source.Dispose()
                self.describe(output['grade'])
                self.set_status(u'계획안 표시 중 · 현황 복귀 또는 사본 저장')
            else:
                self.result = output['path']
                record = output['history']
                counts = record.get('counts') or {}
                text = u'저장 완료 · '+os.path.basename(os.path.dirname(self.result))
                if action=='correct':
                    text = u'사본에 {0}면 적용 · 아래 새 사본 열기로 확인하세요.'.format(counts.get('applied',0))
                    if record['status']=='fell_back':
                        text = u'검증 보류 · 보정 전 결과로 저장했습니다.'
                if action=='restore':
                    text = u'원복 사본 저장 완료 · 기존 문서는 유지됩니다.'
                self.set_status(text)
                self.show_result.Text = u'새 사본 위치 열기'
                Rhino.RhinoApp.WriteLine(self.result)
        except Exception as exc:
            self.set_status(unicode(exc)[:140],True)
            Rhino.RhinoApp.WriteLine(traceback.format_exc())
        finally:
            shutil.rmtree(self.work,ignore_errors=True)
            self.enable()

    def describe(self,g):
        self.current = g
        net = g['fill']-g['cut']
        delta = u'0.0' if abs(net)<.05 else u'{0:+,.1f}'.format(net)
        self.totals.Text = (u"EL {0:.3f} m    면적 {1:,.2f} ㎡\n절토 {2:,.1f} ㎥    성토 {3:,.1f} ㎥\n"
                            u"성토 − 절토  {4} ㎥").format(g['level'],g['area'],g['cut'],g['fill'],delta)
        diff = u'자료 없음' if g['road_max'] is None else u'{0:+.2f} m'.format(g['road_max'])
        b = [row[1] for row in g['bands']]
        self.bands.Text = (u'접도 {0:.1f} m · 최대 단차 {1}\n경계 단차 1~2m 구간 {2:.1f} m · 2m 초과 {3:.1f} m'
                           .format(g['road_length'],diff,b[2],b[3]))

    def initial(self,info):
        self.entry = info
        hist = info.get('history') or {}
        c = hist.get('counts') or {}
        self.counts.Text = u'현재 문서   제안 {0}면   ·   보류 {1}면   ·   적용 {2}면'.format(
            c.get('proposed',c.get('eligible',0)),c.get('held',0),c.get('applied',0))
        if hist.get('demoted'):
            self.counts.Text = u'이전 검증 실패로 제안만 허용된 작업입니다.'
        if 'grade' in info:
            g = info['grade']
            if g['slope_available']:
                self.mode.Items.Add(u'안쪽 3m 사면')
            self.balance.Text = u'균형 EL {0:.3f}'.format(g['balance'])
            saved = self.doc.Strings.GetValue('siteplan','grade')
            if saved and list(_marked(self.doc,PLAN)):
                stored = json.loads(saved)
                self.set_value(stored['level'])
                self.mode.SelectedIndex = 1 if stored['mode']=='slope' else 0
                self.describe(stored)
            else:
                self.set_value(g['balance'])
                self.totals.Text = u'현황 지형 · 대지 {0:,.2f} ㎡\n계획고를 입력하거나 균형고를 선택하세요.'.format(g['area'])
            self.ready = True
        else:
            self.totals.Text = info.get('reason',u'계획고를 지원하지 않는 지형입니다.')
        self.set_status(u'절·성토량은 기획 검토용입니다.')

    def closing(self,s,e):
        if self.job and e.CloseReason==F.CloseReason.UserClosing:
            self.set_status(u'계산이나 저장이 끝나면 닫을 수 있습니다.')
            e.Cancel = True

    def closed(self,s,e):
        self.clear_evidence()
        self.timer.Stop()
        self.timer.Dispose()
        if self.job:
            Rhino.RhinoApp.WriteLine(u'이미 시작한 계산은 별도 프로세스에서 마무리됩니다.')
        sc.sticky.pop(self.key,None)


def show():
    doc = sc.doc
    if os.path.normcase(doc.Path or '')!=os.path.normcase(os.environ.get('SITEPLAN_R8_FILE','')):
        return
    key = 'siteplan.plan.'+str(doc.RuntimeSerialNumber)
    if key in sc.sticky:
        sc.sticky[key].Activate()
        return
    win = Planner(doc)
    sc.sticky[key] = win
    win.Show(Rhino.RhinoApp.MainWindow())


if __name__=='__main__':
    show()
