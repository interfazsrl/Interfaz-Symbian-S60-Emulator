"""Skin regions use normalised points and optional clockwise angles in degrees."""
from __future__ import annotations
from PySide6.QtCore import Qt,QPointF,QRectF,QBuffer,QIODevice,QByteArray
from PySide6.QtGui import QImage,QPainter,QPainterPath,QPen,QColor,QLinearGradient,QFont,QPolygonF,QImageReader
import base64, json, math, os
from pathlib import Path
from .keymap import KEYS
DEFAULT_SIZE=(100,100)
MIN_SIZE,MAX_SIZE=50,200
def rect(x,y,w,h,ellipse=False):
    if ellipse:
        return [[x+w*(1+math.cos(i*math.pi/16))/2,y+h*(1+math.sin(i*math.pi/16))/2] for i in range(32)]
    return [[x,y],[x+w,y],[x+w,y+h],[x,y+h]]
def poly(pts): return QPolygonF([QPointF(*p) for p in pts])
def bounds(points):return poly(points).boundingRect()
def read_img(file):
    reader=QImageReader(str(file)); reader.setAutoTransform(True)
    dims=reader.size()
    if not dims.isValid() or dims.width()*dims.height()>55000000: raise ValueError('Invalid image or larger than 55 megapixels.')
    img=reader.read()
    if img.isNull():raise ValueError(reader.errorString())
    if max(img.width(),img.height())>3200:img=img.scaled(3200,3200,Qt.KeepAspectRatio,Qt.SmoothTransformation)
    return img
def encode(img):
    buf=QBuffer();buf.open(QIODevice.WriteOnly)
    if not img.save(buf,'PNG'):raise ValueError('Cannot encode the photo.')
    return bytes(buf.data().toBase64()).decode('ascii')
def save_json(file,data):
    f=Path(file); f.parent.mkdir(exist_ok=True,parents=True)
    t=f.with_suffix(f.suffix+'.tmp')
    t.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
    os.replace(t,f)
def load_skin(file,*,with_size=False,with_angles=False):
    if Path(file).stat().st_size>65000000:raise ValueError('File too large.')
    s=json.loads(Path(file).read_text(encoding='utf-8-sig'))
    if s.get('schema')!=1 or not isinstance(s.get('zones'),dict):raise ValueError('Unknown format.')
    size=s.get('size',DEFAULT_SIZE)
    if not isinstance(size,(tuple,list)) or len(size)!=2 or not all(type(v) is int and MIN_SIZE<=v<=MAX_SIZE for v in size):
        raise ValueError('Invalid skin width or height.')
    for k,pts in s['zones'].items():
        if k not in KEYS or not 3<=len(pts)<=128 or not all(len(p)==2 and all(isinstance(v,(float,int)) and 0<=v<=1 for v in p) for p in pts):
            raise ValueError('Invalid coordinates for '+k)
        if bounds(pts).width()<.001 or bounds(pts).height()<.001:raise ValueError('Region too small.')
    angles=s.get('angles',{})
    if not isinstance(angles,dict) or any(
        key not in s['zones'] or type(a) is not int or not -359<=a<=359
        for key,a in angles.items()
    ):
        raise ValueError('Invalid region rotation.')
    img=QImage.fromData(base64.b64decode(s['image'],validate=True),'PNG')
    if img.isNull():raise ValueError('Missing or damaged image.')
    result=(img,s['zones'])
    if with_size:result+=(tuple(size),)
    if with_angles:result+=({k:a for k,a in angles.items() if a},)
    return result

def saved_skin(phone,path):
    """Older versions also saved the untouched generic drawing as a skin."""
    image,zones,size,angles=load_skin(path,with_size=True,with_angles=True)
    if size==DEFAULT_SIZE and not angles:
        classic,layout=front(phone.title,*phone.size,phone.touch)
        if zones==layout and image.size()==classic.size() and image.convertToFormat(classic.format())==classic:
            return None
    return image,zones,size,angles

def front(model,width,height,touch=False):
    """Draw the default face at 2x; buttons and hit shapes share coordinates."""
    W=340; lcdw=284; lcdh=round(lcdw*height/width); nav=92+lcdh
    H=nav+(118 if touch else 364)
    if model.startswith('N-Gage'):W,H=700,342
    if model=='E71':H=nav+310
    img=QImage(W*2,H*2,QImage.Format_ARGB32_Premultiplied); img.fill(Qt.transparent)
    p=QPainter(img);p.setRenderHint(QPainter.Antialiasing);p.scale(2,2)
    z={}
    def grad(a,b,*colors):
        g=QLinearGradient(*a,*b)
        for i,col in enumerate(colors):g.setColorAt(i/(len(colors)-1),QColor(col))
        return g
    def box(x,y,w,h,r,c,line=None,weight=1):
        p.setPen(QPen(QColor(line),weight) if line else Qt.NoPen)
        p.setBrush(QColor(c) if isinstance(c,str) else c)
        p.drawRoundedRect(QRectF(x,y,w,h),r,r)
    def label(x,y,w,h,t,size=13,c='#e7e7e7',bold=False):
        f=QFont('Segoe UI');f.setPixelSize(size);f.setBold(bold);p.setFont(f)
        p.setPen(QColor(c));p.drawText(QRectF(x,y,w,h),Qt.AlignCenter,t)
    def bind(k,x,y,w,h,oval=False):
        z[k]=rect(x/W,y/H,w/W,h/H,oval)
    def button(k,x,y,w,h,t,c='#ececec',size=16):
        bind(k,x,y,w,h)
        box(x,y,w,h,7,grad((x,y),(x,y+h),'#414141','#262626','#151515'),'#5c5c5c',.8)
        label(x,y,w,h-3,t,size,c,True)
    rim=grad((0,0),(W,0),'#060606','#8a8a8a','#363636','#131313','#3b3b3b','#9a9a9a','#080808')
    if model.startswith('N-Gage'):
        # A landscape housing with the original portrait LCD in the centre.
        box(1,12,W-2,H-24,149,rim,'#555555',2)
        box(8,19,W-16,H-38,142,grad((0,0),(0,H),'#4a4a4a','#111111','#242424'),'#0b0b0b',2)
        box(206,4,270,334,69,rim,'#171717')
        box(212,9,258,324,65,'#151515')
        label(235,16,212,29,'N O K I A',17,'#dddddd',True)
        box(232,47,218,254,9,'#060606','#555555')
        bind('display',237,51,208,246)
        label(265,300,152,28,model.upper(),14,'#eeeeee',True)
        box(40,84,139,139,69,grad((45,84),(112,211),'#cecece','#6d6d6d','#c3c3c3'),'#1a1a1a',2)
        for key,x,y,w,h in [('left',42,132,43,43),('right',134,132,43,43),
                            ('up',88,86,43,43),('down',88,178,43,43)]:
            button(key,x,y,w,h,'')
            box(x+w/2-3,y+h/2-3,6,6,3,'#eeeeee')
        button('f6',87,131,45,45,'OK','#efefef',14)
        button('f5',112,40,72,33,'-')
        button('f7',486,43,64,33,'-')
        button('f8',61,232,61,33,'Menu','#eeeeee',13)
        button('backspace',127,232,53,33,'C')
        button('f2',125,270,66,33,'CALL','#41e58f',12)
        button('f3',489,267,66,33,'END','#ff6b74',12)
        for i,k in enumerate(['1','2','3','4','5','6','7','8','9','f9','0','f10']):
            col=i%3;row=i//3
            button(k,482+col*54,82+row*45+(col-1)*3,49,39,KEYS[k],
                   '#fc9d71' if k in ('5','7') else '#eeeeee',18)
        p.end()
        return img,z
    if not touch:
        box(14,150,312,H-152,30,rim,'#3d3d3d')
        box(19,164,302,H-173,25,'#131313','#575757')
        if model=='E71':
            for row,letters in enumerate(('qwertyuiop','asdfghjkl','zxcvbnm')):
                for col,k in enumerate(letters):
                    x=(W-len(letters)*29)/2+col*29
                    button(k,x,nav+121+row*39,27,36,k.upper(),'#f1f1f1',14)
            for k,x,w,t in [('shift',28,54,'Shift'),('f9',85,33,'*'),('spc',121,96,'Space'),
                            ('f10',220,33,'#'),('ret',256,54,'Enter')]:
                button(k,x,nav+238,w,35,t,'#f1f1f1',13)
        for n,k in enumerate([] if model=='E71' else ['1','2','3','4','5','6','7','8','9','f9','0','f10']):
            y=nav+127+n//3*54; x=27+(n%3)*96
            button(k,x,y,93,50,'')
            label(x,y-2,46,49,KEYS[k],22,'#f7f7f7',True)
            label(x+38,y,50,48,['','abc','def','ghi','jkl','mno','pqrs','tuv','wxyz','+',' ',''][n],13,'#d7d7d7')
    box(1,1,W-2,nav+110,34,rim,'#5e5e5e')
    box(7,6,W-14,nav+98,30,grad((0,0),(0,nav+100),'#393939','#151515','#090909','#292929'),'#191919')
    box(13,11,W-26,nav+88,27,'#0f0f0f','#4a4a4a')
    label(26,21,97,32,model,13,'#c2c2c2',True)
    box(133,29,75,9,5,'#050505','#3e3e3e')
    for i in range(16):box(140+4*i,31,1,5,0,'#2e2e2e')
    box(264,17,43,33,10,'#191919','#393939')
    box(276,22,22,22,11,'#080808','#444444');box(281,27,12,12,6,'#2a2a2a');box(283,28,4,4,2,'#646464')
    box(23,61,294,lcdh+10,5,'#030303','#454545')
    bind('display',28,66,lcdw,lcdh)
    label(97,67+lcdh,146,23,'N O K I A',13,'#d0d0d0',True)
    if touch:
        for i,(k,t,c) in enumerate([('f2','CALL','#36e190'),('f8','MENU','#f3f3f3'),('f3','END','#ff5e65')]):
            button(k,29+i*95,nav+14,90,54,t,c,13)
    else:
        for i,(k,t,col) in enumerate([('f5','-','#bbbbbb'),('f7','-','#bbbbbb'),('f8','Menu','#dbdbdb'),('backspace','C','#dbdbdb'),('f2','CALL','#41e58f'),('f3','END','#ff6b74')]):
            if model.startswith('N95') and k=='backspace':
                button('multimedia',215,nav+33,63,28,'Media',col,12)
                button(k,280,nav+33,35,28,t,col,13)
            else:button(k,25+i%2*190,nav+3+i//2*30,100,28,t,col,13)
        x=129;y=nav+3
        box(x,y,82,88,21,grad((x,y),(x+50,y+75),'#bfbfbf','#424242','#848484','#d1d1d1'),'#8c8c8c')
        box(x+3,y+3,76,82,18,'#2a2a2a','#090909')
        box(x+19,y+21,44,46,10,grad((x,y),(x,y+60),'#757575','#1a1a1a'),'#909090',2)
        bind('f6',x+19,y+21,44,46)
        for k,r in zip(('up','left','right','down'),[(18,0,46,21),(0,20,19,48),(63,20,19,48),(18,67,46,21)]):
            a,b,w,h=r;bind(k,x+a,y+b,w,h);box(x+a+w/2-2,y+b+h/2-2,4,4,2,'#cbcbcb')
    p.end()
    return img,z
