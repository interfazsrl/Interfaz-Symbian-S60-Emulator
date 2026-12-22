from PySide6.QtCore import Qt,QRectF,QRect,QSize,QPointF
from PySide6.QtGui import QFont,QPainter,QPen,QColor,QPixmap,QIcon,QPalette,QPolygonF
from PySide6.QtWidgets import QStyledItemDelegate,QStyle,QLabel,QPushButton,QFrame
from .devices import PHONES, ROOT
STYLE="""
QWidget { color: #252321; font: 10pt "Segoe UI"; }
QMainWindow, #main {background: #f3f2ef;}
#side,#inspector {background:#fffefa;}
QSplitter#phonePanels::handle:horizontal {background:#dedbd6;}
QSplitter#phonePanels::handle:horizontal:hover {background:#FF4800;}
#inspector {border-left:1px solid #dedbd6;}
#top {border-bottom:1px solid #dedbd6;background:#fffefa;}
#bottom {border-top:1px solid #dad8d4;background:#fffefa;}
#title {font: 600 15pt "Segoe UI"; color:#1c1917;}
#brand {font: 700 14pt "Segoe UI";}
#version {font: 600 9pt "Segoe UI";color:#a2370e;}
#helpSide {background:#f6f4f1;}
QSplitter#helpSplit::handle:horizontal {background:#e8e5e0;}
QSplitter#helpSplit::handle:horizontal:hover {background:#FF4800;}
QDialog QListWidget#helpTopics {border:none;background:transparent;outline:none;}
QListWidget#helpTopics::item {border-radius:7px;padding:10px 9px;margin:1px 0;}
QListWidget#helpTopics::item:hover {background:#efece8;}
QDialog QListWidget#helpTopics::item:selected {color:#a2370e;background:#ffe8de;}
#stepNumber {color:#a2370e;background:#ffe8de;border-radius:12px;font:600 10pt "Segoe UI";}
#stepHeading {font:600 11pt "Segoe UI";}
#stepText {color:#504943;}
#small {font: 9pt "Segoe UI";color:#625f5b;}
#files {background:#f4f2ee;color:#2d2b28;font:10pt "Consolas";padding:12px;border:1px solid #e6e1d9;border-radius:6px;}
#kicker {font: 600 8pt "Segoe UI";color:#726d66;letter-spacing:1px;}
#saved {color:#a2370e; font: 600 9pt "Segoe UI";}
#dimension {border:1px solid #d9d4cd;border-radius:7px;background:#ffffff;}
#dimension QSpinBox {border:none;background:#ffffff;padding:2px;font-weight:600;}
#dimension QSpinBox:focus {background:#fff2ea;}
#dimension QPushButton {border:none;border-radius:5px;background:transparent;padding:0;min-width:24px;min-height:28px;color:#625f5b;font:600 12pt "Segoe UI";}
#dimension QPushButton:hover {background:#fff2ea;color:#a2370e;}
#inspector QPushButton#sizeReset {padding:3px 4px;background:transparent;border:none;color:#a2370e;font:600 9pt "Segoe UI";}
#inspector QPushButton#sizeReset:disabled {color:#928d86;}
#inspector QPushButton#sizeReset:hover:enabled {background:#fff2ea;}
QPushButton, QComboBox, QLineEdit {border:1px solid #d9d4cd;border-radius:7px;background:#ffffff;padding:7px 10px;}
QPushButton {font-weight:600;}
QPushButton:hover, QComboBox:hover {background:#fff2ea;border:1px solid #e5a487}
QPushButton:checked {background:#FF4800;color:#ffffff;border-color:#FF4800;}
QPushButton:disabled {background:#f4f3f0;color:#9a9691;border-color:#e1dfdb;}
QPushButton#primary:enabled {background:#FF4800;border-color:#FF4800;color:#ffffff;}
QPushButton#primary:hover {background:#FF4800;border-color:#bf3600;color:#ffffff;}
QPushButton#stop {background:#33302d;color:#ffffff;border-color:#33302d;}
QPushButton#subtle {background:transparent;border-color:transparent;color:#5c5752;}
QPushButton#subtle:hover {background:#f1eee9;}
QListWidget{outline:none;border:none;background:transparent;}
QLineEdit{background:#f6f5f2;color:#1d1b19;}
QComboBox::drop-down{border:none;width:24px;}
QComboBox::down-arrow{image:url("DOWN_ICON");width:10px;height:7px;}
QComboBox QAbstractItemView {background:#ffffff;selection-background-color:#FF4800;selection-color:#ffffff;outline:0;}
QToolTip{color:#fff;background:#342d29;padding:4px;}
QScrollArea{border:none;background:transparent;}
QScrollBar:vertical{background:transparent;width:6px;margin:0;}
QScrollBar::handle:vertical{background:#cbc6c0;border-radius:3px;min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QMessageBox, QDialog{background:#fffefa;}
QFileDialog QAbstractItemView, QDialog QListView, QDialog QTreeView, QMenu {
  color:#252321; background-color:#ffffff;alternate-background-color:#fbf9f6;
  selection-background-color:#FF4800;selection-color:white;border:1px solid #dedbd6;
}
QFileDialog QTreeView::item, QFileDialog QListView::item {min-height:23px;}
QFileDialog QAbstractItemView::item:selected, QMenu::item:selected {color:white;background:#FF4800;}
QFileDialog QHeaderView, QHeaderView::section {color:#302d29;background:#f3f1ed;}
QHeaderView::section {padding:5px;border:none;border-right:1px solid #dedbd6;border-bottom:1px solid #dedbd6;}
QFileDialog QToolButton {background:#fffefa;color:#252321;border:1px solid transparent;padding:4px;}
QFileDialog QToolButton:hover, QFileDialog QToolButton:checked {background:#ffeade;border:1px solid #e8cdbf;border-radius:4px;}
QDialog QLineEdit, QDialog QDoubleSpinBox, QDialog QSpinBox {background:white;color:#252321;}
QMenu::item {padding:6px 21px;}
QListWidget#photos {background:#f4f2ee;border-radius:9px;padding:5px;border:1px solid #e6e3dd;}
QFrame#rule{background:#e3e1dd;max-height:1px;}
"""
def apply_style(app):
    """Keep palette roles in sync with the light style, including unpolished child views."""
    app.setStyle('Fusion')
    if hasattr(app.styleHints(),'setColorScheme'):
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    palette=QPalette()
    for role,hexcode in {
        QPalette.Window:'#fffefa',QPalette.WindowText:'#252321',
        QPalette.Base:'#ffffff',QPalette.AlternateBase:'#f7f5f2',QPalette.Text:'#252321',
        QPalette.Button:'#faf9f7',QPalette.ButtonText:'#252321',QPalette.BrightText:'#ffffff',
        QPalette.Highlight:'#FF4800',QPalette.HighlightedText:'#ffffff',
        QPalette.PlaceholderText:'#76716b',QPalette.Link:'#a2370e',QPalette.Light:'#ffffff',
        QPalette.Mid:'#d8d5d0',QPalette.Midlight:'#f1efeb',QPalette.Dark:'#8a837c',
        QPalette.ToolTipBase:'#342d29',QPalette.ToolTipText:'#ffffff'
    }.items():palette.setColor(role,QColor(hexcode))
    for role in (QPalette.WindowText,QPalette.Text,QPalette.ButtonText):
        palette.setColor(QPalette.Disabled,role,QColor('#928d86'))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.replace('DOWN_ICON',(ROOT/'assets'/'down.xpm').as_posix()))
def label(s,role='small'):
    a=QLabel(s);a.setObjectName(role);a.setTextFormat(Qt.PlainText);return a
def button(s,fn,role=''):
    a=QPushButton(s);a.setObjectName(role);a.setCursor(Qt.PointingHandCursor)
    a.setFocusPolicy(Qt.NoFocus);a.clicked.connect(fn);return a
def panel(n):
    w=QFrame();w.setObjectName(n);return w
def icon():
    # Keep the original symbol sharp at fractional Windows display scales.
    img=QPixmap(256,256)
    img.fill(Qt.transparent)
    symbol=QPixmap(str(ROOT/'assets'/'interfaz-a.png'))
    p=QPainter(img)
    p.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#000000'))
    p.drawEllipse(QRectF(1,1,254,254))
    p.drawPixmap(QRectF(12,5,232,232),symbol,QRectF(symbol.rect()))
    p.end()
    return img
class PhoneItem(QStyledItemDelegate):
    def sizeHint(self,option,index):return QSize(156,55)
    def paint(self,p,opt,index):
        m=PHONES[index.row()];on=bool(opt.state & QStyle.State_Selected)
        hot=bool(opt.state & QStyle.State_MouseOver)
        p.save();p.setRenderHint(QPainter.Antialiasing)
        r=opt.rect.adjusted(0,1,-1,-1);p.setPen(Qt.NoPen)
        if on or hot:
            p.setBrush(QColor('#ffe8de' if on else '#f1f0eb'));p.drawRoundedRect(r,8,8)
        x,y=r.left()+12,r.center().y()
        c=QColor('#ae3507' if on else '#6c6661')
        picture=index.data(Qt.DecorationRole)
        if picture and not picture.isNull():
            picture.paint(p,QRect(r.left()+2,y-23,38,46),Qt.AlignCenter)
        else:
            p.setPen(QPen(c,1.3));p.setBrush(Qt.NoBrush)
            wide=m.size[0]>m.size[1];w=18 if wide else 14
            p.drawRoundedRect(QRectF(x,y-12,w,25),3,3)
            p.setBrush(c);p.setPen(Qt.NoPen);p.drawRoundedRect(QRectF(x+3,y-9,w-6,16 if m.touch else 10),1,1)
            if m.touch:p.drawEllipse(QPointF(x+7,y+10),1,1)
            else:
                for j in (5,8):
                    for i in (0,1,2):p.drawEllipse(QPointF(x+w/2+(i-1)*3,y+j),.85,.85)
        p.setPen(QColor('#25221e'));p.setFont(QFont('Segoe UI',10,QFont.DemiBold))
        room=max(0,r.width()-42-(26 if m.state.is_file() else 6))
        p.drawText(x+30,y-1,p.fontMetrics().elidedText(m.title,Qt.ElideRight,room))
        p.setPen(c);p.setFont(QFont('Segoe UI',8))
        p.drawText(x+30,y+15,p.fontMetrics().elidedText(m.code+'   /   '+m.edition,Qt.ElideRight,room))
        if m.state.is_file():
            center=r.right()-13
            p.setPen(Qt.NoPen)
            if self.parent() and self.parent().property('runningPhone')==m.code:
                p.setBrush(QColor('#FF4800'));p.drawEllipse(QPointF(center,y),3.4,3.4)
            else:
                p.setBrush(QColor('#18864B'))
                p.drawPolygon(QPolygonF([QPointF(center-3.5,y-5.5),QPointF(center+5.5,y),QPointF(center-3.5,y+5.5)]))
        p.restore()
