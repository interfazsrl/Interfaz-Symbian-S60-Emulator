from io import BytesIO
from pathlib import Path
import stat,queue,struct,time,shlex,json,zlib,logging,re
import paramiko
from PySide6.QtCore import Signal,QThread
from PySide6.QtGui import QImage
import machine
from .devices import ROOT,DATA
from .skins import save_json
from .memory import phone_mb, storage_mb
from . import resources
from .variants import active, variant_id, route, roles
import socket
import threading
import secrets
from concurrent.futures import ThreadPoolExecutor
from base64 import b64encode
from PySide6.QtCore import QBuffer, QIODevice, Qt

from guest.rom_camera93 import CAMERA_BOARDS
from .audio import PhoneAudio

CAMERA_MODELS = frozenset(('nokia3650','nokia7650','nokia6600','nokia6630','nokian70')) | CAMERA_BOARDS

def _sensor_jpeg(image):
    """Center crop to the 4:3 sensor. Run outside the GUI thread."""
    scaled = image.scaled(640, 480, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    frame = scaled.copy((scaled.width()-640)//2, (scaled.height()-480)//2, 640, 480)
    # Sensor memory is shared with the native still-image capture buffer.
    for quality in (86, 74, 60):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if frame.save(buffer, 'JPEG', quality) and buffer.size() <= 256 * 1024:
            return b64encode(buffer.data()).decode('ascii')
    return ''

_startup_lock = threading.Lock()
_warmup = None


def warm_engine(phones):
    """Hide cold appliance startup behind the phone picker on installed systems."""
    global _warmup
    if not machine.ready() or not any(p.engine and p.state.is_file() for p in phones):
        return False

    def prepare():
        try:
            with connect():
                pass
        except Exception:
            # A user action can retry and show the actual engine error.
            logging.exception('Background engine startup')

    _warmup = threading.Thread(target=prepare, name='Engine startup')
    _warmup.start()
    return True


def connect(cancelled=None, *, required=0):
    ssh = _connect(cancelled)
    try:
        machine.engine_disk.verify_space(ssh, machine.VM, required)
    except Exception:
        ssh.close()
        raise
    return ssh


def _connect(cancelled):
    if _warmup and _warmup is not threading.current_thread():
        while _warmup.is_alive():
            if cancelled and cancelled():
                raise InterruptedError()
            _warmup.join(.1)
    # Most requests are folder changes on an already running device. Open
    # one authenticated connection instead of probing the SSH banner twice.
    try:
        return machine.connect()
    except (socket.error,EOFError,paramiko.SSHException):
        with _startup_lock:
            machine.up()
    last=None
    for _ in range(22):
        if cancelled and cancelled():
            raise InterruptedError()
        try:
            return machine.connect()
        except (socket.error,EOFError,paramiko.SSHException) as exc:
            last=exc;time.sleep(1)
    raise RuntimeError('Cannot connect to the local engine. '+str(last))

def publish_helper(sftp,source,remote):
    # An open card browser and a starting virtual phone can share helpers.
    # Commit the whole script atomically so concurrent readers never see an
    # empty or partly uploaded module.
    temp=remote+'.'+secrets.token_hex(10)+'.tmp'
    try:
        if source.name=='ESTARTCOMP.TXT':
            # Source archives can contain LF. EStart expects CRLF and the
            # ROM composer embeds the uploaded drive map byte for byte.
            data=source.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
            sftp.putfo(BytesIO(data),temp,file_size=len(data))
        else:
            sftp.put(str(source),temp)
        sftp.posix_rename(temp,remote)
    except Exception:
        try:sftp.remove(temp)
        except OSError:pass
        raise

def poweroff():
    if _warmup and _warmup.is_alive():
        def after_start():
            _warmup.join()
            poweroff()
        threading.Thread(target=after_start, name='Engine shutdown').start()
        return
    try:
        with machine.connect() as c:
            _,out,_=c.exec_command('sudo /usr/bin/systemctl poweroff',timeout=6)
            out.read()
    except Exception:logging.exception('Shutdown')

class Runner(QThread):
    debug_lines=Signal(list)
    debug_paused=Signal(bool)
    debug_panic=Signal()
    record_input=Signal(tuple)
    activity=Signal(str,str)
    resource_sample=Signal(dict)
    resource_message=Signal(str)
    n95_landscape=Signal(bool)
    bt_state=Signal(int)
    bt_file=Signal(str,bytes)
    bt_message=Signal(str)
    camera_ready=Signal(bool)
    camera_receipt=Signal()
    viewfinder=Signal()
    frame=Signal(QImage)
    message=Signal(str)
    failed=Signal(str)
    success=Signal(str)
    install_ready=Signal(bool)
    install_error=Signal(str)
    def __init__(self,model,action='run',pairs=None):
        super().__init__()
        self.model=model;self.action=action;self.pairs=pairs or []
        self.version,self.variant=(model.version,'') if action=='build' else active(model)
        self.engine,self.instance=route(model,self.version,self.variant)
        self.storage=storage_mb(model)
        self.memory=phone_mb(model) if action=='run' else 0
        self.pending=queue.SimpleQueue()
        self.watchers={}
        self.wake=threading.Event()
        self.stopping=False
        self.camera_available=False
        self.audio=PhoneAudio(self) if action=='run' else None
        self.controls=resources.load(model) if action=='run' else None
        self.pose=0
        if self.audio:
            self.audio.configure(self.controls['volume'],self.controls['buffer_ms'])
        self.online=False
        self.operator=None
        self.bluetooth=False
        self.bt_scan=0
        self._inquiry_lock=threading.Lock()
        self._inquiry_token=None
        self.gateway=None
        self._camera_lock=threading.Lock()
        self._sensor=None
        self.available=False
        self.diagnostic=b''
    def set_pose(self,angle):
        if self.action=='run' and not self.stopping and resources.has_accelerometer(self.model) and self.pose!=angle:
            self.pose=angle
            self.send('gravity-view',angle)
    def apply_resources(self,settings):
        if self.stopping or self.action!='run':return
        current=resources.normalize(self.model,settings)
        self.audio.configure(current['volume'],current['buffer_ms'])
        if resources.runtime(current)!=resources.runtime(self.controls):
            self.send('resources-config',resources.runtime(current))
        self.controls=current
    def camera_frame(self,image):
        with self._camera_lock:
            if not self.camera_available or self.stopping:return False
            if image is None:
                self._sensor=None
                self.send('camera','')
            elif image.isNull():return False
            else:
                self._sensor=QImage(image)
                self.wake.set()
        return True
    def _camera_update(self,channel):
        with self._camera_lock:
            image,self._sensor=self._sensor,None
        if image is not None and not self.stopping and self.camera_available:
            payload=_sensor_jpeg(image)
            channel.sendall((json.dumps(['camera',payload])+'\n').encode())
    def install(self,path):
        if self.stopping or not self.available or self.action!='run' or self.model.legacy:return False
        path=Path(path)
        if path.suffix.lower() not in ('.sis','.sisx') or not path.is_file():
            raise ValueError('Choose an existing SIS or SISX file.')
        if not 0<path.stat().st_size<=268435456:
            raise ValueError('Choose a non-empty package up to 256 MB.')
        self.available=False
        self.install_ready.emit(False)
        self.send('stage',path)
        return True
    def stage(self,ssh,path):
        name='ifz_'+secrets.token_hex(10)+path.suffix.lower()
        remote='engine/build/instances/'+self.instance+'/'+name
        with ssh.open_sftp() as s:
            def progress(sent,total):
                if self.stopping:raise InterruptedError('Phone stopped.')
            try:
                s.get_channel().settimeout(30)
                s.put(str(path),remote,callback=progress)
            except Exception:
                try:s.remove(remote)
                except OSError:pass
                raise
        return name
    def bt_exchange(self,ssh,upload=None,download=None):
        root='engine/build/studio-bt/'+self.instance+'-files/'
        try:
            with ssh.open_sftp() as s:
                s.get_channel().settimeout(30)
                if upload:
                    token='tx-'+secrets.token_hex(12)
                    path=Path(upload)
                    if not path.is_file() or path.stat().st_size>16*1024*1024:
                        raise ValueError('Choose a file up to 16 MB.')
                    s.put(str(path),root+token)
                    if not self.stopping:self.send('bt-send',token,path.name)
                else:
                    token,name,size=download
                    with s.open(root+token,'rb') as src:
                        data=src.read(size+1)
                    s.remove(root+token)
                    if len(data)!=size:raise ValueError('Incomplete Bluetooth file.')
                    if not self.stopping:self.bt_file.emit(name,data)
        except (ValueError,OSError,EOFError,paramiko.SSHException) as exc:
            if not self.stopping:self.bt_message.emit('Bluetooth transfer failed. '+str(exc))
    def bt_inquiry(self,token):
        # A cancelled search can be restarted before Windows finishes. Reply
        # to the newest request only, without blocking video, sound or input.
        with self._inquiry_lock:
            busy=self._inquiry_token is not None
            self._inquiry_token=token
        if not busy:
            threading.Thread(target=self._discover,daemon=True).start()

    def _discover(self):
        from .bt_windows import discover_devices,BluetoothUnavailableError
        rows=[]
        try:
            rows=[[address,name,cod,paired] for name,address,cod,paired in discover_devices()[:32]]
            reason='ok'
        except BluetoothUnavailableError:
            reason='unavailable'
        except TimeoutError:
            reason='timeout'
        except Exception:
            reason='error'
        with self._inquiry_lock:
            token,self._inquiry_token=self._inquiry_token,None
        if self.bluetooth and not self.stopping:
            self.send('bt-results',token,rows,reason)
            if reason=='ok':
                self.activity.emit('Bluetooth',f'Host scan completed ({len(rows)} device{"s" if len(rows)!=1 else ""})')

    def read_notifications(self,data,ssh=None):
        lines=(self.diagnostic+data).split(b'\n')
        # A Symbian process list can span several SSH reads.
        self.diagnostic=lines.pop()[-65536:]
        for line in lines:
            if not line.startswith(b'STUDIO ') or self.stopping:continue
            try:event,value=json.loads(line[7:])
            except (TypeError,ValueError):continue
            if event=='debug-lines' and isinstance(value,list):
                self.debug_lines.emit([s[:2048] for s in value[:256] if isinstance(s,str)])
                continue
            if event=='debug-paused' and type(value) is bool:
                self.debug_paused.emit(value)
                continue
            if event=='debug-panic' and value is True:
                self.debug_panic.emit()
                continue
            if event=='resources' and isinstance(value,dict):
                self.resource_sample.emit(value)
                continue
            if event=='n95-landscape' and type(value) is bool and self.model.board_code in ('RM-159','RM-320'):
                self.n95_landscape.emit(value)
                continue
            if event=='resource-message' and isinstance(value,str):
                self.resource_message.emit(value[:240])
                self.activity.emit('Resources',value[:240])
                continue
            if event=='storage' and isinstance(value,list) and len(value)==2 and all(type(n) is int and 0<=n<=65536 for n in value):
                try:
                    state=json.loads(self.model.state.read_text(encoding='utf-8'))
                    if (isinstance(state,dict) and active(self.model)==(self.version,self.variant)
                            and state.get('storage_defaults')!=value):
                        save_json(self.model.state,dict(state,storage_defaults=value))
                except (ValueError,OSError):pass
            if event=='ready':
                self.available=bool(value)
                self.install_ready.emit(self.available)
            if event=='camera' and self.model.engine in CAMERA_MODELS:
                self.camera_available=value is True and not self.stopping
                self.activity.emit('Camera','Phone camera ready' if self.camera_available else 'Phone camera offline')
                self.camera_ready.emit(self.camera_available)
            if event=='sensor' and self.camera_available and value is True:
                self.camera_receipt.emit()
            if event=='viewfinder' and self.camera_available and value is True:
                self.viewfinder.emit()
            if (event=='network' and self.online and ssh is not None and not self.gateway
                    and type(value) is int and 32768 <= value <= 65535):
                from .internet import Internet
                self.gateway=Internet(ssh,value,lambda message:self.activity.emit('Network',message),
                                      wap=self.model.edition=='S60 1st')
            if event=='message':self.message.emit(str(value))
            if event=='error':self.install_error.emit(str(value))
            if self.bluetooth:
                if event=='bt-inquiry' and type(value) is int and 0<value<1<<63:
                    self.activity.emit('Bluetooth','Device search started')
                    self.bt_inquiry(value)
                if event=='bt-state' and type(value) is int and value in range(4):
                    self.bt_scan=value
                    self.bt_state.emit(value)
                if event=='bt-message':self.bt_message.emit(str(value))
                if (event=='bt-file' and isinstance(value,list) and len(value)==3 and
                        isinstance(value[0],str) and re.fullmatch('rx-[a-f0-9]{24}',value[0]) and
                        isinstance(value[1],str) and len(value[1])<=240 and
                        type(value[2]) is int and 0<=value[2]<=16*1024*1024):
                    self.send('bt-receive',value)
    def send(self,*v):
        # Resources, profiler and global stats can watch the same phone concurrently.
        if len(v)==2 and v[0] in ('resources-watch','resources-processes'):
            before=self.watchers.get(v[0],0)
            after=max(0,before+(1 if v[1] else -1))
            self.watchers[v[0]]=after
            if bool(before)==bool(after):return
        if v and v[0] in ('key','ptr','gravity-view','gravity-preview','resources-config'):self.record_input.emit(v)
        self.pending.put(v)
        self.wake.set()
    def stop(self):
        if not self.stopping:self.send('quit')
        self.stopping=True
    def upload(self,ssh):
        with ssh.open_sftp() as s:
            publish_helper(s,ROOT/'bridge.py','engine/studio-bridge.py')
            publish_helper(s,ROOT/'studio_nand.py','engine/studio_nand.py')
            if self.action=='run':
                for helper in ('studio_resources.py','studio_graphics.py','studio_gravity.py','studio_debug.py'):
                    publish_helper(s,ROOT/helper,'engine/'+helper)
                publish_helper(s,ROOT/'guest/studio_audio.py','engine/studio_audio.py')
                if self.bluetooth:
                    radio=('legacy_bluetooth' if self.model.legacy else
                           'bluetooth_808' if self.model.board_code=='RM-807' else 'bluetooth_eka2')
                    for helper in ('studio_bluetooth.py','bt_object_push.py',radio+'.py'):
                        publish_helper(s,ROOT/'guest'/helper,'engine/'+helper)
                if self.model.legacy and self.model.engine not in ('nokia6630','nokian70'):
                    publish_helper(s,ROOT/'guest/legacy_sound.py','engine/legacy_sound.py')
                if self.online and self.model.legacy:
                    publish_helper(s,ROOT/'guest/legacy_network.py','engine/legacy_network.py')
                if not self.model.legacy:
                    publish_helper(s,ROOT/'guest/access_point.py','engine/access_point.py')
                    if self.model.board_code=='RM-38':
                        publish_helper(s,ROOT/'guest/build3250.py','engine/build3250.py')
                        lcd='nokia-3250-rm38/lcd3250.cpp'
                        publish_helper(s,ROOT/'guest'/lcd,'engine/models/'+lcd)
            if self.action=='build':
                publish_helper(s,ROOT/'studio_product.py','engine/studio_product.py')
            if self.action=='run' and not self.model.legacy:
                publish_helper(s,ROOT/'guest/studio_net.py','engine/studio_net.py')
                publish_helper(s,ROOT/'guest/modern_operator.py','engine/modern_operator.py')
                publish_helper(s,ROOT/'studio_touch.py','engine/studio_touch.py')
                if self.model.board_code=='RM-807':
                    from setup_engine import send_graphics
                    for helper in ('mesa_runtime.py','mesa_check.c'):
                        publish_helper(s,ROOT/'guest'/helper,'engine/'+helper)
                    send_graphics(s)
                if self.model.board_code=='RM-530':
                    publish_helper(s,ROOT/'guest/keyboard_e72.py','engine/keyboard_e72.py')
                if self.model.board_code=='RM-55':
                    publish_helper(s,ROOT/'guest/hinge93.py','engine/hinge93.py')
                for helper in ('rom_camera93.py','camera93_sensor.py'):
                    publish_helper(s,ROOT/'guest'/helper,'engine/'+helper)
            if self.action!='build':
                helper='studio_card.py' if self.model.legacy else 'studio_storage.py'
                publish_helper(s,ROOT/helper,'engine/'+helper)
            if self.action=='build' and self.model.board_code in ('RM-38','RM-132'):
                publish_helper(s,ROOT/'guest/arm926.py','engine/arm926.py')
            if self.model.legacy and self.action in ('build','run'):
                publish_helper(s,ROOT/'studio_variants_legacy.py','engine/studio_variants_legacy.py')
                if self.action=='run':
                    for helper in ('camera_engine.py','camera_frame.h'):
                        publish_helper(s,ROOT/'guest'/helper,'engine/'+helper)
            elif self.action=='build' and self.model.board_code in ('RM-38','RM-55'):
                n93=self.model.board_code=='RM-55'
                board='nokia-n93-rm55' if n93 else 'nokia-3250-rm38'
                base='engine/models/'+board
                try:s.mkdir(base)
                except OSError:
                    if not stat.S_ISDIR(s.stat(base).st_mode):raise
                extra='runtimefeatures.txt' if n93 else 'lcd3250.cpp'
                for f in ('model.toml','ESTARTCOMP.TXT','isi-replies.txt','keymap.toml',extra):
                    publish_helper(s,ROOT/'guest'/board/f,base+'/'+f)
                if n93:
                    publish_helper(s,ROOT/'guest'/board/'lcd_n93.mmp','engine/src/standins/lcd/lcd_n93.mmp')
                    for f in ('thermal93.mmp','thermal93.cpp'):
                        publish_helper(s,ROOT/'guest'/board/f,'engine/src/standins/bootprops/'+f)
                helpers=('build93.py','xip93.py') if n93 else ('build3250.py','xip3250.py')
                for f in helpers:
                    publish_helper(s,ROOT/'guest'/f,'engine/'+f)
            elif self.action=='build' and self.variant:
                publish_helper(s,ROOT/'studio_modern.py','engine/studio_modern.py')
                if self.model.board_code=='RM-807':
                    publish_helper(s,ROOT/'guest/build_khr.sh','engine/studio-khr.sh')
            omap=self.model.engine=='nokian70' or (self.online and self.model.engine=='nokia6630')
            if self.action=='run' and (not self.model.legacy or omap):
                try:s.mkdir('engine/studio-guest')
                except OSError:
                    if not stat.S_ISDIR(s.stat('engine/studio-guest').st_mode):raise
                if omap:
                    publish_helper(s,ROOT/'guest/build_n70.py','engine/studio-guest/build_n70.py')
                else:
                    if self.bluetooth:
                        helpers=(('bluetooth_808_build.sh',) if self.model.board_code=='RM-807' else
                                 ('bluetooth_eka2.sh','bluetooth_eka2.def','bluetooth_eka2.cpp'))
                        for item in helpers:
                            publish_helper(s,ROOT/'guest'/item,'engine/studio-guest/'+item)
                    if self.online:
                        publish_helper(s,ROOT/'guest/build_ap.sh','engine/studio-guest/build_ap.sh')
                        publish_helper(s,ROOT/'guest/access_point.cpp','engine/studio-guest/access_point.cpp')
                    if self.model.board_code=='RM-55':
                        for item in ('video93.def','video93.h','video93_clip.h'):
                            publish_helper(s,ROOT/'guest'/item,'engine/studio-guest/'+item)
                    if self.model.engine in CAMERA_BOARDS:
                        for helper in ('build_camera93.sh','camera93.def','camera93.cpp','camera93_base.h','camera93_sensor.h'):
                            publish_helper(s,ROOT/'guest'/helper,'engine/studio-guest/'+helper)
                    for helper in ('icon_color.py','icon_pixmap.py','icon_raster.py'):
                        publish_helper(s,ROOT/'guest'/helper,'engine/'+helper)
                    publish_helper(s,ROOT/'guest/build_icons.py','engine/studio_icons.py')
                    publish_helper(s,ROOT/'guest/startup_rom.py','engine/studio_startup.py')
                    for name in ('studio_live.py','studio_memory.py','studio_probe.py'):
                        publish_helper(s,ROOT/name,'engine/'+name)
                    for name in ('build.sh','open_package.cpp','resource_probe.cpp','gravity.cpp'):
                        publish_helper(s,ROOT/'guest'/name,'engine/studio-guest/'+name)
            if not self.pairs:return
            base=('incoming/' if self.action=='build' else 'packages/')+self.instance
            for folder in (base.split('/')[0],base):
                try:s.mkdir(folder)
                except OSError:
                    if not stat.S_ISDIR(s.stat(folder).st_mode):raise
            for f in s.listdir_attr(base):
                if stat.S_ISREG(f.st_mode):s.remove(base+'/'+f.filename)
            for path,name in self.pairs:
                if Path(name).name!=name or '/' in name or name in ('.','..'):raise ValueError('Invalid name')
                self.message.emit('Local transfer   /   '+name)
                s.put(str(path),base+'/'+name)
    def job(self,ssh):
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:self.stream(ssh,pool)
            finally:
                self.stopping=True
                if self.gateway:
                    self.gateway.close()
                    self.gateway=None
                self.available=False
                self.camera_available=False
                self._sensor=None
    def select_build(self):
        # Never route a different language or build into an existing phone's drives.
        try:
            original=self.model.stock_match([p for p,_ in self.pairs])
        except ValueError:
            original=None
        # These boards need per-import files even for the example pack.
        if self.model.template or self.model.board_code in ('RM-38','RM-55','RM-807') or original!=self.pairs or self.version!=self.model.version:
            self.variant=variant_id(self.model,self.version,self.pairs)
        self.engine,self.instance=route(self.model,self.version,self.variant)
    def stream(self,ssh,pool):
        if self.action=='build':self.select_build()
        self.upload(ssh)
        if self.stopping:return
        action=self.action;model=self.model
        self.message.emit({'run':'Starting Symbian...','build':'Checking firmware and building the image...','package':'Copying to the virtual memory card...','photo':'Sending photo to the virtual memory card...'}[action])
        channel=ssh.get_transport().open_session()
        args=['python3','-u','studio-bridge.py',action,self.engine,self.instance]
        if action!='build':args.extend(map(str,(self.memory,*self.storage)))
        env=[]
        if action=='run' and self.online:
            args.append('--internet')
            if self.operator:
                env.append('IFZ_OPERATOR='+self.operator)
        if action=='run' and self.bluetooth and model.engine:args.append('--bluetooth')
        if action=='run' and resources.runtime(self.controls)!=resources.runtime(resources.ORIGINAL):
            env.append('IFZ_RESOURCES='+json.dumps(resources.runtime(self.controls),separators=(',',':')))
        if env:args[:0]=['env',*env]
        if action=='build':
            files={role:name for (role,_),(_,name) in zip(roles(model),self.pairs)}
            args.append(json.dumps(files,separators=(',',':')))
            if model.template and not model.legacy:args.append(model.code)
        channel.exec_command('cd engine && '+shlex.join(args))
        buf=bytearray();diag=b'';ending=None;transfer=None
        while True:
            if action=='run':
                if transfer and transfer.done():
                    if not self.stopping:
                        try:
                            token=transfer.result()
                            self.send('install',token)
                        except Exception as exc:
                            self.available=True
                            self.install_ready.emit(True)
                            self.install_error.emit('Could not send this file. '+str(exc))
                    transfer=None
                while not self.pending.empty():
                    item=self.pending.get()
                    if item[0] in ('bt-receive','bt-upload'):
                        if self.bluetooth and not self.stopping:
                            key='download' if item[0]=='bt-receive' else 'upload'
                            pool.submit(self.bt_exchange,ssh,**{key:item[1]})
                        continue
                    if item[0]=='stage':
                        if not self.stopping:transfer=pool.submit(self.stage,ssh,item[1])
                        continue
                    channel.sendall((json.dumps(item)+'\n').encode())
                    if item[0]=='quit':
                        ending=time.monotonic()+35
                        if self.gateway:
                            self.gateway.close()
                            self.gateway=None
                if self.camera_available:self._camera_update(channel)
            if channel.recv_stderr_ready():
                data=channel.recv_stderr(32768)
                if action=='run':self.read_notifications(data,ssh)
                diag=(diag+data)[-16384:]
            if channel.recv_ready():
                b=channel.recv(131072)
                if action=='run':
                    buf.extend(b)
                    latest=None
                    while len(buf)>=8:
                        w,h,n=struct.unpack_from('!HHI',buf)
                        if w==h==0:
                            if not 0<n<=32768 or n%4:raise RuntimeError('Invalid audio packet.')
                            if len(buf)<8+n:break
                            self.audio.submit(bytes(buf[8:n+8]))
                            del buf[:8+n]
                            continue
                        if not (0<w<=2048 and 0<h<=2048 and n<=18_000_000):raise RuntimeError('Invalid frame.')
                        if len(buf)<n+8:break
                        latest=w,h,buf[8:n+8];del buf[:n+8]
                    if latest:
                        w,h,data=latest
                        raw=zlib.decompress(data)
                        if len(raw)!=4*w*h:raise RuntimeError('Incomplete image.')
                        self.frame.emit(QImage(raw,w,h,4*w,QImage.Format_RGB32).copy())
                else:diag=(diag+b)[-16384:]
                continue
            if channel.exit_status_ready() and not channel.recv_stderr_ready():break
            if ending and time.monotonic()>ending:raise TimeoutError('The phone took too long to stop.')
            if action=='run':
                # Dispatch keys immediately even while the screen is static.
                self.wake.wait(.004)
                self.wake.clear()
            else:self.msleep(60)
        code=channel.recv_exit_status()
        if code!=0 or (action=='run' and not self.stopping):
            _,out,_=ssh.exec_command('tail -n 25 '+self.instance+'.log',timeout=6)
            detail=out.read().decode(errors='replace')+'\n'+diag.decode(errors='replace')
            (DATA/'last-error.txt').write_text(detail,encoding='utf-8')
            latest=detail.rsplit(' python3 tools/sydb/sydb.py --instance ',1)[-1]
            if 'No space left on device' in latest:
                raise RuntimeError('The local emulator disk is full. Free space in the emulator before retrying. See .local/last-error.txt for details.')
            if action=='build':
                cause=next((x for x in reversed(detail.split('Traceback')[0].splitlines()) if x.strip()),'')
                if 'ModuleNotFoundError:' in detail:cause=detail.split('ModuleNotFoundError:')[-1].splitlines()[0]
                raise RuntimeError('Could not import '+model.code+'. '+cause[-230:]+'\nSee .local/last-error.txt for details.')
            raise RuntimeError('Operation failed. See .local/last-error.txt for details.\n'+detail.strip()[-580:])
        if action=='build':
            save_json(model.state,dict(model=model.engine,firmware=self.version,variant=self.variant,files=[n for _,n in self.pairs]))
        if action=='photo':self.success.emit(r'Photo saved to E:\Images. Open it in Symbian File manager.')
        elif action=='package':self.success.emit('Open the package in E:\\Install using Symbian File manager.')
        elif action=='build':self.success.emit('Firmware '+self.version+' is ready for '+model.display_name+'.')
    def run(self):
        try:
            if self.action=='build' and not self.model.engine:
                from .rom_library import store
                store(self.model,self.version,self.pairs,self.message.emit)
                self.success.emit(f'Firmware {self.version} imported. No emulated board for {self.model.code} yet.')
                return
            self.message.emit('Starting local engine...')
            required=sum(Path(path).stat().st_size for path,_ in self.pairs)
            with connect(required=required) as ssh:self.job(ssh)
        except Exception as e:
            logging.exception('Session')
            self.failed.emit(str(e))
