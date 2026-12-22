# coding: utf-8
"""Viewport-only evidence colours, no document objects, layers or materials changed."""
import Rhino
import System.Drawing as D

palette={'record':D.Color.FromArgb(28,149,104),'derived':D.Color.FromArgb(50,121,206),
         'estimate':D.Color.FromArgb(237,145,30),'review':D.Color.FromArgb(208,75,83)}


def _render_meshes(obj,depth=0):
    """Resolve instance definition objects in their own local coordinates."""
    if depth>8:
        return
    if isinstance(obj,Rhino.DocObjects.InstanceObject):
        for child in obj.InstanceDefinition.GetObjects():
            for piece in _render_meshes(child,depth+1):
                piece.Transform(obj.InstanceXform)
                yield piece
        return
    g=obj.Geometry
    if isinstance(g,Rhino.Geometry.Mesh):
        yield g.DuplicateMesh()
    elif isinstance(g,Rhino.Geometry.Extrusion):
        meshes=Rhino.Geometry.Mesh.CreateFromExtrusion(g,Rhino.Geometry.MeshingParameters.FastRenderMesh)
        if isinstance(meshes,Rhino.Geometry.Mesh):
            yield meshes
        elif meshes:
            for piece in meshes:
                yield piece


class EvidenceView(Rhino.Display.DisplayConduit):
    def __init__(self,doc,mode):
        self.serial=doc.RuntimeSerialNumber
        self.mode=mode
        self.skip=set()
        self.batches={}
        self.counts={}
        self.boxes={}
        self.outside=set()
        for obj in doc.Objects:
            a=obj.Attributes
            kind=a.GetUserString('siteplan.confidence')
            if not kind or kind not in palette or obj.IsHidden or obj.IsInstanceDefinitionGeometry:
                continue
            if not doc.Layers[a.LayerIndex].IsVisible:
                continue
            self.counts[kind]=self.counts.get(kind,0)+1
            if mode=='view':
                self.boxes[obj.RuntimeSerialNumber]=obj.Geometry.GetBoundingBox(True)
                continue
            if mode=='hide':
                if a.GetUserString('siteplan.inferred')=='1':
                    self.skip.add(obj.RuntimeSerialNumber)
                continue
            meshes=list(_render_meshes(obj))
            if not meshes:
                continue
            batch=self.batches.get(kind)
            if batch is None:
                batch=Rhino.Geometry.Mesh()
                self.batches[kind]=batch
            for m in meshes:
                batch.Append(m)
                m.Dispose()
            self.skip.add(obj.RuntimeSerialNumber)
        for kind,batch in self.batches.items():
            batch.VertexColors.CreateMonotoneMesh(palette[kind])
        if not self.counts:
            raise ValueError(u'자료 신뢰도 정보가 있는 새 결과를 열어 주세요.')

    def ObjectCulling(self,e):
        if self.mode=='view':
            sn=e.RhinoObjectSerialNumber
            box=self.boxes.get(sn)
            if box is not None and box.IsValid and not e.Viewport.IsVisible(box):
                self.outside.add(sn)
                e.CullObject=True
            return
        if e.RhinoObjectSerialNumber in self.skip:
            e.CullObject=True

    def PreDrawObjects(self,e):
        if not e.RhinoDoc or e.RhinoDoc.RuntimeSerialNumber!=self.serial:
            return
        for batch in self.batches.values():
            e.Display.DrawMeshFalseColors(batch)

    def stop(self):
        self.Enabled=False
        for batch in self.batches.values():
            batch.Dispose()
        self.batches.clear()
        self.skip.clear()
        self.boxes.clear()
