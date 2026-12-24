from .skins import *
from .design import night
from PySide6.QtWidgets import QWidget, QLabel
from PySide6.QtCore import Signal
from PySide6.QtGui import QRadialGradient,QTransform
import copy
class Face(QWidget):
    changed=Signal()
    selected=Signal(str)
    key=Signal(str,bool)
    touch=Signal(int,int,bool)
    hint=Signal(str)
    def __init__(self):
        super().__init__()
        self.setMouseTracking(True);self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._background=QImage();self._background_key=None
        self.setMinimumSize(250,360)
        self.turn=False;self.n95_landscape=None;self.rotation=0;self.mode='play';self.shape='rect';self.target='display'
        self.zoom=1.;self.pan=QPointF();self.drag=None;self.drawing=[];self.history=[];self.skin_size=DEFAULT_SIZE
        self.down=set();self.mousekey='';self.image=QImage();self.frame=QImage()
        self.pending_frame=False
        self.frames_shown=0
        self.fps_value=0.
        self.fps=QLabel(self)
        self.fps.setAlignment(Qt.AlignCenter)
        self.fps.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.fps.setStyleSheet('background:rgba(255,254,250,224);color:#322e2b;'
                               'border:1px solid #dedbd6;border-radius:6px;font:600 9pt "Segoe UI";')
        self.fps.setFixedSize(72,26)
        self.fps.hide()
        self.zones={};self.angles={};self.native=(240,320);self.caption='POWER OFF';self.touch_enabled=False
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fps.move(self.width()-self.fps.width()-14,14)
    def start_fps(self,now):
        self.frames_shown=0
        self.fps_value=0.
        self.pending_frame=False
        self.sample_time=now
        self.fps.setText('0 FPS')
        self.fps.show()
    def update_fps(self,now):
        elapsed=now-self.sample_time
        if elapsed>0:
            self.fps_value=self.frames_shown/elapsed
            self.fps.setText(f'{self.fps_value:.0f} FPS')
            self.frames_shown=0
            self.sample_time=now
    def load(self,img,zones,size=DEFAULT_SIZE,angles=None):
        self.image=img;self.zones=zones;self.angles=dict(angles or {})
        self.skin_size=size;self.history=[];self.drawing=[];self.drag=None;self.fit()
    def set_frame(self,img):
        self.frame=img
        if 'display' in self.zones:
            # Include fractional edge pixels and any bars left by a change in orientation.
            lcd=self.region('display').boundingRect()
            self.update(lcd.toAlignedRect().adjusted(-1,-1,1,1))
    def set_skin_size(self,width,height):
        if self.skin_size==(width,height):return
        self.cancel();self.remember();self.skin_size=(width,height)
        self.changed.emit();self.update()
    def set_angle(self,angle):
        if self.target not in self.zones or self.angles.get(self.target,0)==angle:return
        self.cancel();self.remember()
        if angle:self.angles[self.target]=angle
        else:self.angles.pop(self.target,None)
        self.changed.emit();self.update()
    def fit(self):
        self.pan=QPointF();self.zoom=1.;self.update()
    def set_target(self,k):
        self.cancel();self.target=k;self.update()
    def quarters(self,*,lcd=False):
        # The N95 media keys go on the left (-90), but its portrait
        # framebuffer needs +90. Keep that offset relative to the bezel.
        bezel=(self.rotation-int(self.turn))%4 if self.mode=='play' else 0
        # A left turn can trigger the same native LCD orientation even
        # with the keypad open. A portrait app must keep its original axes.
        flip=self.turn if self.n95_landscape is None else self.n95_landscape and bezel==3
        return (bezel+2)%4 if lcd and flip else bezel
    def turned(self):
        return bool(self.quarters()%2)
    def unrotate(self,x,y,limit,*,lcd=False):
        q=self.quarters(lcd=lcd)
        if q==1:return y,limit-x
        if q==2:return limit-x,limit-y
        if q==3:return limit-y,x
        return x,y
    def geom(self):
        iw,ih=self.image.width(),self.image.height()
        w,h=iw*self.skin_size[0]/100,ih*self.skin_size[1]/100
        if self.turned():iw,ih,w,h=ih,iw,h,w
        # Percentages refer to the upright photo. Downscale oversized skins as a
        # whole so their controls remain reachable until the user zooms in.
        s=self.zoom*min((self.width()-24)/max(1,iw,w),(self.height()-36)/max(1,ih,h))
        return QRectF((self.width()-w*s)/2+self.pan.x(),(self.height()-h*s)/2+self.pan.y(),w*s,h*s)
    def normal(self,p):
        g=self.geom()
        x=max(0.,min(1.,(p.x()-g.x())/g.width()))
        y=max(0.,min(1.,(p.y()-g.y())/g.height()))
        return list(self.unrotate(x,y,1.))
    def skin_transform(self):
        x,y,w,h=self.geom().getRect()
        q=self.quarters()
        if q==1:return QTransform(0,h,-w,0,x+w,y)
        if q==2:return QTransform(-w,0,0,-h,x+w,y+h)
        if q==3:return QTransform(0,-h,w,0,x,y+h)
        return QTransform(w,0,0,h,x,y)
    def local(self,xy):return self.skin_transform().map(QPointF(*xy))
    def frame_rect(self,r):
        if self.frame.isNull():return r
        w,h=self.frame.width(),self.frame.height()
        if self.turned():w,h=h,w
        scale=min(r.width()/w, r.height()/h)
        dst=QRectF(0,0,w*scale,h*scale)
        dst.moveCenter(r.center())
        return dst
    def draw_image(self,p,bounds,img,*,lcd=False):
        p.save()
        r=bounds
        q=self.quarters(lcd=lcd)
        if q:
            p.translate(bounds.center())
            p.rotate(90*q)
            w,h=bounds.width(),bounds.height()
            if q%2:w,h=h,w
            r=QRectF(-w/2,-h/2,w,h)
        p.drawImage(r,img)
        p.restore()
    def points(self,pts):return self.skin_transform().map(poly(pts))
    def region_transform(self,key,center):
        # Rotate in pixels, after scaling. A turn in normalised coordinates
        # would distort the outline on any non-square photo.
        return (QTransform().translate(center.x(),center.y()).rotate(self.angles.get(key,0))
                .translate(-center.x(),-center.y()))
    def region(self,key):
        shape=self.points(self.zones[key])
        if key not in self.angles:return shape
        return self.region_transform(key,shape.boundingRect().center()).map(shape)
    def edit_point(self,pos,original):
        if self.target in self.angles:
            pivot=self.skin_transform().map(bounds(original).center())
            pos=self.region_transform(self.target,pivot).inverted()[0].map(pos)
        return self.normal(pos)
    def recenter(self,original,edited):
        # A vertex edit can move the pivot. Keep all untouched vertices
        # fixed on the photo by compensating for that shift in the base map.
        if self.target not in self.angles:return edited
        transform=self.skin_transform()
        pivot=transform.map(bounds(original).center())
        center=bounds(edited).center()
        rotated=self.region_transform(self.target,pivot).map(transform.map(center))
        delta=transform.inverted()[0].map(rotated)-center
        shifted=[[x+delta.x(),y+delta.y()] for x,y in edited]
        if any(v < -1e-9 or v > 1+1e-9 for pair in shifted for v in pair):return None
        return [[min(1.,max(0.,v)) for v in pair] for pair in shifted]
    def draw_background(self,p,geometry):
        grd=QRadialGradient(self.width()/2,self.height()*.48,max(self.height(),self.width())*.76)
        grd.setColorAt(0,QColor('#383940' if night() else '#fffcf8'));grd.setColorAt(1,QColor('#18191d' if night() else '#e6e3df'))
        p.fillRect(self.rect().adjusted(0,0,1,1),grd)
        if not self.image.isNull():self.draw_image(p,geometry,self.image)
    def paintEvent(self,e):
        p=QPainter(self)
        # One viewport-sized layer, even at maximum zoom. Skin edits, panning,
        # rotation and moving to another DPI all change the cache key.
        g=self.geom();dpr=self.devicePixelRatioF()
        key=(self.image.cacheKey(),self.size(),g,self.quarters(),dpr,night())
        hints=QPainter.Antialiasing|QPainter.SmoothPixmapTransform
        if self._background_key!=key:
            layer=QImage(math.ceil(self.width()*dpr),math.ceil(self.height()*dpr),QImage.Format_RGB32)
            if not layer.isNull():
                layer.setDevicePixelRatio(dpr)
                painter=QPainter(layer);painter.setRenderHints(hints)
                self.draw_background(painter,g);painter.end()
                self._background=layer;self._background_key=key
        if self._background_key==key:p.drawImage(0,0,self._background)
        else:
            p.setRenderHints(hints)
            self.draw_background(p,g)
        p.setRenderHints(hints)
        if self.image.isNull():p.end();return
        if 'display' in self.zones:
            r=self.points(self.zones['display']).boundingRect()
            p.save()
            if 'display' in self.angles:
                p.setTransform(self.region_transform('display',r.center()),True)
            p.fillRect(r,QColor('#101010'))
            if not self.frame.isNull():
                self.draw_image(p,self.frame_rect(r),self.frame,lcd=True)
                # Count a new guest frame once, even when Qt merges several
                # updates or repaints the skin without receiving a new frame.
                if self.pending_frame and e.region().intersects(p.transform().mapRect(r).toAlignedRect()):
                    self.frames_shown+=1
                    self.pending_frame=False
            elif self.mode!='edit':
                p.setPen(QColor('#d4d2ce'));p.setFont(QFont('Segoe UI',9,600));p.drawText(r,Qt.AlignCenter|Qt.TextWordWrap,self.caption)
            p.restore()
        if self.mode!='edit':
            p.end();return
        for k in self.zones:
            active=k in self.down; focus=k==self.target
            shape=self.region(k);color=QColor('#FF4800' if active or focus else '#e9d8c8')
            p.setPen(QPen(color,2 if active or focus else 1));color.setAlpha(96 if active else 40 if focus else 16)
            p.setBrush(color);p.drawPolygon(shape)
            if focus and self.mode=='edit':
                p.setPen(QPen(QColor('#632408'),1));p.setBrush(QColor('#FF7c42'))
                radius=3.8 if len(shape)<=16 else 2.7
                for pt in shape:p.drawEllipse(pt,radius,radius)
        if self.drawing:
            points=self.points(self.drawing)
            p.setPen(QPen(QColor('#FF4800'),1.8,Qt.DashLine))
            p.setBrush(QColor(255,72,0,65))
            if self.shape=='poly':
                p.drawPolyline(points)
                for v in points:p.drawEllipse(v,4,4)
            else:p.drawPolygon(points)
        p.end()
    def remember(self):
        self.history=(self.history+[(copy.deepcopy(self.zones),self.skin_size,self.angles.copy())])[-60:]
    def undo(self):
        self.cancel()
        if self.history:self.zones,self.skin_size,self.angles=self.history.pop();self.changed.emit();self.update()
    def cancel(self):
        if self.drag and self.drag[0] in ('move','vertex','corner') and self.history:
            self.zones,self.skin_size,self.angles=self.history.pop()
        self.drag=None;self.drawing=[];self.update()
    def remove_zone(self):
        self.cancel()
        if self.target in self.zones:
            self.remember();del self.zones[self.target];self.angles.pop(self.target,None)
            self.changed.emit();self.update()
    def hit(self,point):
        for k in reversed(self.zones):
            if k!='display' and self.region(k).containsPoint(point,Qt.OddEvenFill):return k
        if 'display' in self.zones and self.region('display').containsPoint(point,Qt.OddEvenFill):return 'display'
        return ''
    def send_touch(self,pos,is_down):
        r=self.frame_rect(self.points(self.zones['display']).boundingRect())
        if r.isEmpty():return
        if 'display' in self.angles:
            pos=self.region_transform('display',r.center()).inverted()[0].map(pos)
        # Measure from the center to keep a centered tap exact on fractional skin bounds.
        delta=pos-r.center()
        x,y=[round(32767*max(0,min(1,0.5+q))) for q in (delta.x()/r.width(),delta.y()/r.height())]
        x,y=self.unrotate(x,y,32767,lcd=True)
        self.last_touch=(x,y)
        self.touch.emit(x,y,is_down)
    def mousePressEvent(self,e):
        self.setFocus();pt=e.position()
        if e.button()==Qt.MiddleButton or (e.button()==Qt.RightButton and not self.drawing):
            self.drag=('pan',pt-self.pan);self.setCursor(Qt.ClosedHandCursor);return
        if e.button()==Qt.RightButton:self.finish_polygon();return
        if e.button()!=Qt.LeftButton:return
        k=self.hit(pt)
        if not k and not self.geom().adjusted(-3,-3,3,3).contains(pt):
            if self.mode!='edit' or self.shape!='move' or self.target not in self.angles:return
        if self.mode!='edit':
            self.mousekey=k
            if k=='display':
                if self.touch_enabled:self.send_touch(pt,True)
                else:self.hint.emit('This phone has no touchscreen. Use the keypad.')
            elif k:self.key.emit(k,True)
            return
        if self.shape=='move':
            current=self.zones.get(self.target)
            if current:
                distance,i=min(((pt-p).manhattanLength(),i) for i,p in enumerate(self.region(self.target)))
                if distance<10:
                    if e.modifiers() & Qt.AltModifier and self.target!='display':
                        reduced=current[:i]+current[i+1:]
                        if len(reduced)>=3 and min(bounds(reduced).width(),bounds(reduced).height())>.003:
                            reduced=self.recenter(current,reduced)
                            if reduced:
                                self.remember();self.zones[self.target]=reduced;self.changed.emit();self.update()
                        return
                    self.remember()
                    kind='corner' if self.target=='display' else 'vertex'
                    self.drag=(kind,pt,current,i);return
            if k:
                self.selected.emit(k);self.remember();self.drag=('move',pt,self.zones[k],-1)
            return
        v=self.normal(pt)
        if self.shape=='poly' and self.target!='display':
            if len(self.drawing)>=3 and (self.local(self.drawing[0])-pt).manhattanLength()<10:
                self.finish_polygon();return
            if len(self.drawing)<128:self.drawing.append(v)
        else:
            self.drag=('draw',v);self.drawing=[]
        self.update()
    def finish_polygon(self):
        if self.shape=='poly' and len(self.drawing)>=3:self.commit()
    def commit(self):
        pts=self.drawing;self.drawing=[]
        if len(pts)>=3 and min(bounds(pts).width(),bounds(pts).height())>.003:
            self.remember();self.zones[self.target]=pts;self.angles.pop(self.target,None);self.changed.emit()
        self.update()
    def mouseMoveEvent(self,e):
        pos=e.position()
        if self.mousekey=='display' and self.touch_enabled:self.send_touch(pos,True)
        if not self.drag:
            self.setCursor((Qt.OpenHandCursor if self.shape=='move' else Qt.CrossCursor) if self.mode=='edit' else Qt.PointingHandCursor if self.hit(pos) else Qt.ArrowCursor);return
        kind,start,*etc=self.drag
        if kind=='pan':
            self.pan=pos-start;self.update();return
        if kind=='draw':
            x,y=self.normal(pos);dx=x-start[0];dy=y-start[1]
            self.drawing=rect(min(x,start[0]),min(y,start[1]),abs(dx),abs(dy),self.shape=='ellipse' and self.target!='display')
        else:
            old,idx=etc;b=bounds(old)
            if kind=='move':
                # Rotated edges can extend beyond the photo. Use unclipped
                # mouse deltas, then constrain only the stored coordinates.
                delta=pos-start;g=self.geom()
                dx=delta.x()/g.width();dy=delta.y()/g.height()
                dx=max(-b.left(),min(1-b.right(),dx));dy=max(-b.top(),min(1-b.bottom(),dy))
                new=[[max(0,min(1,a+dx)),max(0,min(1,c+dy))] for a,c in old]
            else:
                x,y=self.edit_point(pos,old)
                if kind=='corner':
                    ox=b.right() if idx in (0,3) else b.left();oy=b.bottom() if idx<2 else b.top()
                    if min(abs(ox-x),abs(oy-y))<.004:return
                    new=rect(min(x,ox),min(y,oy),abs(x-ox),abs(y-oy))
                else:new=old[:];new[idx]=[x,y]
                new=self.recenter(old,new)
            if new and min(bounds(new).width(),bounds(new).height())>.003:self.zones[self.target]=new
        self.update()
    def mouseReleaseEvent(self,e):
        key=self.mousekey;self.mousekey=''
        if key=='display':
            if self.touch_enabled:self.send_touch(e.position(),False)
        elif key:self.key.emit(key,False)
        if self.drag:
            what=self.drag[0];self.drag=None
            if what=='draw':self.commit()
            elif what!='pan':
                if self.history and self.zones==self.history[-1][0]:self.history.pop()
                else:self.changed.emit()
        self.update()
    def mouseDoubleClickEvent(self,e):
        if self.mode=='edit' and self.shape=='poly':self.finish_polygon()
        elif self.mode=='edit' and self.shape=='move' and e.button()==Qt.LeftButton:
            self.cancel()
            pts=self.zones.get(self.target,[])
            if self.target=='display' or not pts or len(pts)>=128:return
            # Work in screen pixels so the hit tolerance stays constant at any zoom.
            pos=e.position();best=9.;insert=None
            vertices=self.region(self.target)
            if any((v-pos).manhattanLength()<6 for v in vertices):return
            for i,b in enumerate(vertices):
                a=vertices[i-1];d=b-a
                length2=QPointF.dotProduct(d,d)
                if length2<1:continue
                t=QPointF.dotProduct(pos-a,d)/length2
                if not 0<t<1:continue
                point=a+t*d
                distance=(pos-point).manhattanLength()
                if distance<best:
                    best=distance;insert=(i,self.edit_point(point,pts))
            if insert:
                self.remember();pts.insert(*insert);self.changed.emit();self.update()
        else:self.mousePressEvent(e)
    def wheelEvent(self,e):
        if not self.geom().contains(e.position()):return
        a=self.normal(e.position());self.zoom=max(1.,min(8.,self.zoom*1.16**(e.angleDelta().y()/120)))
        self.pan+=e.position()-self.local(a)
        if self.zoom==1:self.pan=QPointF()
        self.update()
