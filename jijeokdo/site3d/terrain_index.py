"""Queries against saved triangles only. No triangulation over water or holes."""
import numpy as np
import shapely as sh


class Tin:
    def __init__(self,data):
        self.xyz=np.asarray(data['nodes'],float)[:,:3][np.asarray(data['triangles'],int)]
        self.xy=self.xyz[:,:,:2]
        self.tree=sh.STRtree(sh.polygons(self.xy))

    def height(self,p,idx):
        a,b,c=self.xyz[idx]
        u,v=np.linalg.solve(np.array([b[:2]-a[:2],c[:2]-a[:2]]).T,np.asarray(p[:2])-a[:2])
        return float(a[2]+u*(b[2]-a[2])+v*(c[2]-a[2]))

    def sample(self,p):
        ids=self.tree.query(sh.Point(p[:2]),predicate='intersects')
        return self.height(p,ids[0]) if len(ids) else None
