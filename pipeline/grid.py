"""Non-overlapping equal-area search rectangles around supplied railway lines."""
import json,math
from pathlib import Path
import numpy as np
from pyproj import Transformer,Geod
from pipeline.opencellid import bounds

SIDE=1900 # 3.61 km², safely below the provider's 4 km² maximum.
FORWARD=Transformer.from_crs(4326,6933,always_xy=True)
INVERSE=Transformer.from_crs(6933,4326,always_xy=True)
GEOD=Geod(ellps='WGS84')

def tiles(path,radius_km=10):
    if not 1<=radius_km<=20:raise ValueError('Choose a 1–20 km corridor.')
    value=json.loads(Path(path).read_text(encoding='utf-8'));samples=[]
    for feature in value['features']:
        geometry=feature.get('geometry') or {}
        paths=[geometry['coordinates']] if geometry.get('type')=='LineString' else geometry.get('coordinates',[]) if geometry.get('type')=='MultiLineString' else []
        for coords in paths:
            a=np.asarray(coords,dtype=float)[:,:2]
            if len(a)<2:continue
            if not np.isfinite(a).all() or not ((a[:,0]>=67)&(a[:,0]<=99)&(a[:,1]>=6)&(a[:,1]<=38)).all():raise ValueError('Geometry outside India bounds.')
            _,_,distance=GEOD.inv(a[:-1,0],a[:-1,1],a[1:,0],a[1:,1])
            n=np.maximum(1,np.ceil(distance/500).astype(int));index=np.repeat(np.arange(len(n)),n)
            starts=np.repeat(np.cumsum(n)-n,n);fraction=(np.arange(len(index))-starts)/n[index]
            samples.append(np.vstack([a[index]+fraction[:,None]*(a[index+1]-a[index]),a[-1]]))
    if not samples:raise ValueError('No railway lines.')
    a=np.concatenate(samples);lon,lat=a[:,0],a[:,1];x,y=FORWARD.transform(lon,lat)
    gx=np.floor(x/SIDE).astype(int);gy=np.floor(y/SIDE).astype(int)
    # +500 m avoids holes between samples; the atlas applies the actual 10 km filter.
    radius=radius_km*1000+500;extent=math.ceil(radius/1400)+2
    x0=int(gx.min())-extent;y0=int(gy.min())-extent
    nx=int(gx.max())-x0+extent+1;ny=int(gy.max())-y0+extent+1
    longitude=np.asarray(INVERSE.transform(np.arange(x0,x0+nx+1)*SIDE,np.zeros(nx+1))[0])
    latitude=np.asarray(INVERSE.transform(np.zeros(ny+1),np.arange(y0,y0+ny+1)*SIDE)[1])
    dx,dy=np.meshgrid(np.arange(-extent,extent+1),np.arange(-extent,extent+1));dx=dx.ravel();dy=dy.ravel()
    mask=np.zeros((ny,nx),dtype=bool);threshold=math.sin(radius/(2*6371000))**2
    for start in range(0,len(lon),700):
        sl=slice(start,start+700);xx=gx[sl,None]-x0+dx;yy=gy[sl,None]-y0+dy
        near_lon=np.clip(lon[sl,None],longitude[xx],longitude[xx+1]);near_lat=np.clip(lat[sl,None],latitude[yy],latitude[yy+1])
        dlat=np.radians(near_lat-lat[sl,None]);dlon=np.radians(near_lon-lon[sl,None])
        h=np.sin(dlat/2)**2+np.cos(np.radians(lat[sl,None]))*np.cos(np.radians(near_lat))*np.sin(dlon/2)**2
        valid=h<=threshold;mask[yy[valid],xx[valid]]=True
    for yy,xx in zip(*np.nonzero(mask)):
        lo,hi=float(latitude[yy]),float(latitude[yy+1]);left,right=float(longitude[xx]),float(longitude[xx+1])
        if lo<6 or hi>38 or left<67 or right>99:continue
        bbox=bounds(','.join(map(str,(lo,left,hi,right))))
        yield f'e6933-{SIDE}-{x0+xx}-{y0+yy}',bbox
