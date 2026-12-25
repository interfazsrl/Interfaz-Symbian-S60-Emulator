"""Runs inside the dedicated Debian build machine from the Qembian tree.
Frame stream and key events travel over an authenticated local SSH channel.
"""
from pathlib import Path
import sys,os,subprocess as sp,time,struct,json,threading,hashlib,shutil,re,zlib
HERE=Path.cwd()
sys.path[:0]=[str(HERE/'tools/sydb'),str(HERE/'tools'),str(HERE/'eka1/tools')]
args=sys.argv[1:];sys.argv=['studio']
mode,model,name=args[:3]
if not re.fullmatch('[a-z0-9._@-]+',model) or not re.fullmatch('s[a-z0-9]+',name):raise ValueError('profile')
old={'ngage':('nem4','nem440.3c1','nem440.326'),'ngageqd':('rh29','RH2941.0C1','RH2941.026'),'nokia6600':('nhl10','NHL105530.C1','NHL105530.26'),'nokian70':('rm84','RM84_51003301.C0','RM84_51003301.V05')}
old['nokia6630']=('rm1','RM1_6.050340_B4.C0R','RM1_6.050340.v27')
old.update({'nokia3650':('nhl8','NHL83041.7C1','NHL83041.726'),
            'nokia7650':('nhl2','NHL23250.6C1','NHL23250.677')})
side=HERE/'build/instances'/name
inbox=Path.home()/'incoming'/name
log=(Path.home()/(name+'.log')).open('a')
sy=['python3','tools/sydb/sydb.py','--instance',name]
sess=['python3','eka1/tools/ngage_sess.py','-s','phone-'+name]
def run(*a,check=True):
    print(time.asctime(),*a,file=log,flush=True)
    return sp.run(a,stdout=log,stderr=sp.STDOUT,check=check,stdin=sp.DEVNULL)
def build():
    from studio_product import product_code
    files=json.loads(args[3])
    product=args[4] if len(args)>4 else None
    if product is not None and product_code(product) != product:
        raise ValueError('Invalid phone product code.')
    if model in old:
        from studio_variants_legacy import build_legacy
        build_legacy(model,name,inbox,[files['core'],files['ppm']],run)
        return
    if model.partition('@')[0]=='nokia-n73-rm132':
        run('python3','arm926.py')
    if '@' in model:
        base,profile=model.split('@',1)
        if base=='nokia-3250-rm38':
            run('python3','build3250.py',profile,inbox,*args[3:])
            return
        if base=='nokia-n93-rm55':
            run('python3','build93.py',profile,inbox,*args[3:])
            return
        from studio_modern import build_modern
        build_modern(base,profile,inbox,files,run,product)
        return
    run('python3','tools/fw/store.py','import',inbox)
    run('python3','tools/fw/inventory.py','--device',model,'--fw-dir',inbox,'--no-abi')
    run('python3','tools/device.py','build',model,'--kernel')
def new():
    if not (side/'instance.toml').exists():run('python3','tools/instance.py','create',name,model)
def phone_client():
    # sydb selects a primary phone at import time unless given an instance.
    # Keep the choice local to sydb. instance.profile separately applies
    # overrides (including a staged change from Custom back to Default).
    saved=sys.argv
    sys.argv=['studio','--instance',name]
    try:
        import sydb
    finally:
        sys.argv=saved
        os.environ.pop('SYBORG_INSTANCE',None)
        os.environ.pop('SYBORG_DEVICE',None)
    return sydb.Client(str(side))
def packages():
    if model in old:
        import ngage_sess as ns
        from studio_card import card_spec
        try:status=ns.call('phone-'+name,{'op':'status'},2)
        except (ConnectionRefusedError,FileNotFoundError):status={}
        if status.get('state') not in (None,'exited'):
            raise ValueError('Stop the virtual phone before copying files.')
        drive=card_spec(model,name,external)
    else:
        from studio_storage import select_volumes
        if not (side/'instance.toml').exists():raise ValueError('Start this phone once to initialize drive E.')
        if phone_client().alive():raise ValueError('Stop the virtual phone before copying files.')
        select_volumes(side,model,internal,external,external_only=True)
        drive=side/'drives/nvmemory2.img'
        if not drive.is_file():raise ValueError('Start this phone once to initialize drive E.')
    if mode=='list':
        from studio_files import execute
        result={}
        result['entries']=execute(drive,'list',json.loads(sys.stdin.readline()),[],HERE,stats=result)
        print(json.dumps(result,ensure_ascii=True))
        return
    if mode=='files':
        from studio_card_ops import manage
        token=args[6]
        if not re.fullmatch('[a-f0-9]{32}',token):raise ValueError('Invalid transfer ID.')
        staging=Path.home()/('card-'+token)
        if staging.is_symlink():raise ValueError('Invalid transfer directory.')
        try:
            request=json.loads((staging/'request.json').read_text(encoding='utf-8'))
            result=manage(drive,request,staging)
            print(json.dumps(result,ensure_ascii=True))
        except (ValueError,OSError,sp.SubprocessError) as err:
            print(json.dumps({'error':str(err)}))
        return
    folder=Path.home()/'packages'/name
    run('mdir','-i',drive,'::/')
    target,allowed={
        'photo':('::/Images',('.jpg','.jpeg')),
        'package':('::/Install',('.sis','.sisx','.jar','.jad')),
    }[mode]
    run('mmd','-i',drive,target,check=False)
    for f in folder.iterdir():
        if not (f.is_file() and f.suffix.lower() in allowed):raise ValueError('Unexpected file type.')
        dest=target+'/'+f.name
        if run('mdir','-i',drive,dest,check=False).returncode==0:
            raise FileExistsError('This file is already on the card. Choose a different name.')
        run('mcopy','-i',drive,f,dest)
        run('mdir','-i',drive,dest)
        f.unlink()
def stop():
    if model in old:run(*sess,'stop',check=False)
    elif (side/'instance.toml').is_file():run(*sy,'stop',check=False)
if mode=='build':build();sys.exit()
internal,external=(int(args[4]),int(args[5])) if len(args)>=6 else (0,0)
if mode in ('photo','package','files','list'):packages();sys.exit()
if mode=='stop':stop();sys.exit()
if mode!='run':raise SystemExit(2)
from PyQt6 import QtCore,QtGui
app=QtCore.QCoreApplication([])
from PyQt6.QtCore import QTimer
import tempfile
done=threading.Event()
import queue
installs=queue.SimpleQueue()
installer=None
prev=None
scratch=None
sensor=None
camera93=None
hinge=None
from studio_audio import PhoneSound
import studio_graphics
import studio_gravity
resource_options=studio_graphics.settings(os.environ.pop('IFZ_RESOURCES','{}'))
monitor=live_graphics=gravity=None
n95_landscape=None
sound=PhoneSound()

def camera_request():
    """Report a live native viewfinder, independently of any PC frames."""
    if done.is_set():return
    if camera93:
        if not camera93.requesting():return
    elif sensor:
        try:(Path(sensor.name)/'request').unlink()
        except FileNotFoundError:return
    else:return
    print('STUDIO ["viewfinder",true]',file=sys.stderr,flush=True)

def publish_sensor(data):
    """Decode only 640x480 JPEGs and atomically replace the single RAM frame."""
    if camera93:
        written=camera93.publish(data)
        return bool(data and written)
    import base64
    target=Path(sensor.name)/'sensor.rgb'
    receipt=target.with_name('received')
    if not data:
        target.unlink(missing_ok=True)
        receipt.unlink(missing_ok=True)
        return
    if not isinstance(data,str) or len(data)>1048576:return
    stream=QtCore.QBuffer()
    stream.setData(base64.b64decode(data,validate=True))
    stream.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader=QtGui.QImageReader(stream,b'jpeg')
    if reader.size()!=QtCore.QSize(640,480):return
    image=reader.read().convertToFormat(QtGui.QImage.Format.Format_RGB888)
    if image.isNull() or image.sizeInBytes()!=640*480*3:return
    temp=target.with_suffix('.next')
    temp.write_bytes(memoryview(image.constBits().asarray(image.sizeInBytes())))
    temp.replace(target)
    if receipt.exists():
        receipt.unlink(missing_ok=True)
        return True
class Refresh(QtCore.QObject):
    # Input arrives on another thread. Only the Qt thread may retime a QTimer.
    wake=QtCore.pyqtSignal()
    limit=QtCore.pyqtSignal(int)
    def __init__(self,timer):
        super().__init__()
        self.timer=timer
        self.wake.connect(self.active)
        self.limit.connect(self.set_limit)
        timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        timer.timeout.connect(self.check)
        self.set_limit(0)
    @QtCore.pyqtSlot(int)
    def set_limit(self,fps):
        self.active_ms,self.idle_ms=studio_graphics.intervals(model in old,fps)
        self.active()
    @QtCore.pyqtSlot()
    def active(self):
        self.until=time.monotonic()+1.2
        if self.timer.interval()!=self.active_ms or not self.timer.isActive():
            self.timer.start(self.active_ms)
    def check(self):
        if self.timer.interval()!=self.idle_ms and time.monotonic()>self.until:
            self.timer.start(self.idle_ms)

def frame(img):
    global prev,n95_landscape
    if img.isNull() or done.is_set():return
    if gravity and gravity.n95 and fb.regs and len(fb.regs)>4:
        turned=(fb.regs[4]&3)==3
        if turned!=n95_landscape:
            n95_landscape=turned
            gravity.landscape=turned
            notify('n95-landscape',turned)
    img=img.convertToFormat(QtGui.QImage.Format.Format_RGB32)
    raw=memoryview(img.constBits().asarray(img.sizeInBytes()))
    stamp=(img.width(),img.height(),zlib.crc32(raw))
    if stamp==prev:return
    prev=stamp
    refresh.active()
    data=zlib.compress(raw,1)
    sys.stdout.buffer.write(struct.pack('!HHI',img.width(),img.height(),len(data))+data)
    sys.stdout.buffer.flush()
def resource_command(op,value):
    if op=='resources-config':
        if not isinstance(value,dict):return
        if 'fps' in value:refresh.limit.emit(studio_graphics.frame_limit(value['fps']))
        if live_graphics:live_graphics.configure(value)
        if gravity:gravity.configure(value)
    if monitor:
        try:monitor.handle(op,value)
        except Exception as exc:
            print('Resource command failed:',exc,file=log,flush=True)
            notify('resource-message','Could not update phone resources.')

def input_loop():
    next_ack=0
    if model not in old:
        from studio_touch import Digitiser
        digitiser=Digitiser(model)
    try:
        for line in sys.stdin:
            a=json.loads(line)
            if a[0]=='quit':break
            if a[0]=='debug' and len(a)==2:
                debug.handle(a[1])
                continue
            if debug.paused and a[0] in ('key','ptr'):
                continue
            if a[0]=='gravity-view' and len(a)==2:
                if gravity:gravity.turn(a[1])
                continue
            if a[0]=='gravity-preview' and len(a)==2 and isinstance(a[1],dict):
                if gravity:gravity.configure(a[1])
                continue
            if a[0] in ('resources-config','resources-watch','resources-processes','resources-kill') and len(a)==2:
                resource_command(*a)
                continue
            if a[0]=='bt-results' and controller and len(a)==4:
                controller.loop.call_soon_threadsafe(controller.radio.windows_results,*a[1:])
                continue
            if a[0]=='bt-send' and controller:
                controller.stage(a[1],a[2])
                continue
            if a[0]=='camera' and (sensor or camera93):
                try:
                    if publish_sensor(a[1]) and time.monotonic()>=next_ack:
                        print('STUDIO ["sensor",true]',file=sys.stderr,flush=True)
                        next_ack=time.monotonic()+.5
                except (ValueError,OSError) as exc:
                    print('Camera frame failed:',exc,file=log,flush=True)
                    print('STUDIO ["camera",false]',file=sys.stderr,flush=True)
                continue
            if a[0] in ('key','ptr','install'):refresh.wake.emit()
            if a[0]=='install' and installer:
                installs.put(a[1])
            if a[0]=='key':
                code,down=a[1:]
                if model in old:
                    with qmp_lock:qmp.cmd('input-send-event',events=[{'type':'key','data':{'down':down,'key':{'type':'qcode','data':code}}}])
                elif hinge:hinge.key(code,down)
                else:c.call({'op':'keyev','keys':[code],'down':down},4)
                if gravity and not down:gravity.key_released(code)
            if a[0]=='ptr' and model not in old:
                x,y,down=a[1:]
                ev=digitiser.events(x,y,down,fb.regs)
                c.call({'op':'qmp','cmd':'input-send-event','args':{'events':ev}},5)
    finally:
        debug.handle('close')
        done.set()
started=False
network=None
online='--internet' in args[6:]
controller=bt_device=None
def notify(event,value):
    # Keep each asynchronous notification and its newline in a single write.
    sys.stderr.write('STUDIO '+json.dumps([event,value])+'\n')
    sys.stderr.flush()
def start_monitor():
    # Resource queries use a separate client and must never prevent startup.
    try:
        from studio_resources import ResourceMonitor
        if model in old:
            client=None
            def status():return ns.call('phone-'+name,{'op':'status'},2)
        else:
            client=phone_client()
            def status():return client.call({'op':'status'},2)
        worker=ResourceMonitor(name,done,notify,status,client=client)
        worker.start()
        return worker
    except Exception as exc:
        print('Resource monitor unavailable:',exc,file=log,flush=True)
        notify('resource-message','Could not start the resource monitor.')
        return None
try:
    if '--bluetooth' in args[6:]:
        from studio_bluetooth import create
        controller=create(name,notify,log)
    if model in old:
        from studio_card import card_options
        card=card_options(model,name,external)
        if card:
            os.environ['IFZ_MMC']='1'
        if controller:
            from legacy_bluetooth import attach_bluetooth
            attach_bluetooth(model,controller.port)
        if model=='nokian70' or (online and model=='nokia6630'):
            # Both OMAP boards need deferred modem retries during packet data.
            target=HERE/'build/qemu-ngage/build/qemu-studio-n70'
            version=target.with_suffix('.version')
            builder=HERE/'studio-guest/build_n70.py'
            stamp=hashlib.sha256(builder.read_bytes()).hexdigest()
            if not target.is_file() or not version.is_file() or version.read_text()!=stamp:
                run('python3',builder)
                if not target.is_file():raise RuntimeError('Missing N70 engine')
                version.write_text(stamp)
            os.environ['NGAGE_QEMU']=str(target)
        if model in ('nokia3650','nokia7650','nokia6600','nokia6630','nokian70'):
            try:
                from camera_engine import camera_engine
                base=os.environ.get('NGAGE_QEMU',HERE/'build/qemu-ngage/build/qemu-system-arm')
                # The online engine combines modem, camera and supported tones in one build.
                binary=str(base) if online else camera_engine(base,tones=model not in ('nokia6630','nokian70'))
                sensor=tempfile.TemporaryDirectory(prefix='studio-camera-',dir='/dev/shm')
                os.environ['IFZ_CAMERA_FRAME']=str(Path(sensor.name)/'sensor.rgb')
                os.environ['IFZ_CAMERA_REQUEST']=str(Path(sensor.name)/'request')
                os.environ['IFZ_CAMERA_RECEIPT']=str(Path(sensor.name)/'received')
                os.environ['NGAGE_QEMU']=binary
            except (OSError,ValueError,RuntimeError,ImportError) as exc:
                print('Live camera unavailable:',exc,file=log,flush=True)
        if model not in ('nokia6630','nokian70'):
            try:
                from legacy_sound import connect_tones
                connect_tones(sound,HERE,model,online)
            except (OSError,ValueError,RuntimeError,ImportError) as exc:
                print('Phone tones unavailable:',exc,file=log,flush=True)
        if online:
            from legacy_network import LegacyNetwork
            network=LegacyNetwork(HERE,model)
        if controller and model in ('nokian70','nokia6630'):
            from legacy_bluetooth import omap_transport
            bt_device=omap_transport(HERE,controller.port,controller.address)
        import ngage_sess as ns
        flash=HERE/'build/ngage/phones'/(name+'.flash');flash.parent.mkdir(parents=True,exist_ok=True)
        options=[] if model=='nokian70' else ['--debug','guest_errors','--catch','']
        if network:options.extend(network.options)
        if sound.temp is not None:
            from legacy_sound import audio_options
            options = audio_options(HERE, model, sound, options)
        from studio_variants_legacy import legacy_options
        if card and 'NGAGE_QEMU' not in os.environ:
            # A failed optional audio/camera build must not leave the original
            # controller handling writes to a persistent card.
            from camera_engine import camera_engine
            base=HERE/'build/qemu-ngage/build/qemu-system-arm'
            os.environ['NGAGE_QEMU']=camera_engine(base,camera=False)
        run(*sess,'start','--model',model,'--flash',flash,*options,*legacy_options(model,name),*card)
        started=True
        if network:
            print('STUDIO '+json.dumps(['network',network.port]),file=sys.stderr,flush=True)
        # A legacy QEMU session accepts just one QMP client at a time.
        # Serialize input and video, including each command's matching reply.
        qmp=ns.Qmp('phone-'+name)
        qmp.s.settimeout(8)
        qmp_lock=threading.Lock()
        # QMP writes a whole PPM per capture. Keep it on tmpfs, off the virtual disk.
        scratch=tempfile.TemporaryDirectory(prefix='studio-lcd-',dir='/dev/shm')
        ppm=str(Path(scratch.name)/'lcd.ppm')
        def read():
            try:
                if not qmp_lock.acquire(blocking=False):return
                try:result=qmp.cmd('screendump',filename=ppm)
                finally:qmp_lock.release()
                if 'error' not in result:frame(QtGui.QImage(ppm))
            except (OSError,ValueError):
                done.set()
        timer=QTimer();timer.timeout.connect(read);refresh=Refresh(timer)
        def live():
            try:
                status=ns.call('phone-'+name,{'op':'status'},2)
                return status.get('state') in ('running','starting')
            except (OSError,ValueError):
                return False
    else:
        new()
        c=phone_client()
        from phone import ShmFb
        from studio_icons import icon_rom
        import studio_live
        if c.alive():raise RuntimeError('This phone is already open.')
        import studio_memory, studio_net
        studio_net.restore_profile(side)
        allocated=studio_memory.configure(name,model,int(args[3]) if len(args)>3 else 0)
        if model.partition('@')[0]=='nokia-e72-rm530':
            import keyboard_e72
            keyboard_e72.configure(model)
        import studio_storage
        fresh=studio_storage.select_volumes(side,model,internal,external)
        sdk=Path(os.environ.get('S60SDK',Path.home()/'work/S60_3rd_FP1/Epoc32'))
        rom=None
        if online:
            import access_point
            studio_live.notify('message','Preparing virtual SIM and Internet access point...')
            rom=access_point.access_rom(name,model,run)
        elif model.partition('@')[0]=='nokia-3250-rm38':
            # Existing imports also need the corrected rotated LCD stride.
            import access_point
            try:rom=access_point.access_rom(name,model,run)
            except (OSError,ValueError,RuntimeError,sp.SubprocessError) as exc:
                print('Display update unavailable:',exc,file=log,flush=True)
                studio_live.notify('message','Could not update the 3250 landscape display driver.')
        if not rom:
            rom=icon_rom(name,model,run)
        if not rom:
            from studio_startup import startup_rom
            rom=startup_rom(name,model)
        camera_type=None
        from rom_camera93 import CAMERA_BOARDS
        if model.partition('@')[0] in CAMERA_BOARDS:
            try:
                from camera93_sensor import Camera93Sensor
                from rom_camera93 import camera_rom, build_provider
                provider=build_provider(sdk,run,model)
                rom=camera_rom(name,model,dll=provider,base_rom=rom)
                camera_type=Camera93Sensor
            except (OSError,ValueError,RuntimeError,ImportError,sp.SubprocessError,struct.error) as exc:
                print('Camera unavailable:',exc,file=log,flush=True)
                studio_live.notify('message','Live camera unavailable. Check the engine installation and firmware.')
        start_command=sy
        if controller:
            studio_live.notify('message','Preparing the Bluetooth controller...')
            if model.partition('@')[0]=='nokia-808-rm807':
                from bluetooth_808 import bluetooth_rom,start_args
                rom=bluetooth_rom(name,model,run,base_rom=rom)
                start_command=start_args(sy,controller.port,controller.address)
            else:
                from bluetooth_eka2 import bluetooth_rom,BluetoothTransport
                rom=bluetooth_rom(name,model,rom,run)
        graphics_rom=['--rom',str(rom)] if rom else []
        agent_flags,opener=studio_live.prepare(side,model,run,log,fresh=fresh)
        bluetooth_808=controller is not None and model.partition('@')[0]=='nokia-808-rm807'
        if agent_flags is not None and (opener or bluetooth_808):
            installer=threading.Thread(target=studio_live.service,args=(c,side,installs,done,log),
                kwargs={'bluetooth_808': bluetooth_808, 'opener': opener},
                daemon=True)
        graphics=studio_graphics.renderer(model,resource_options.get('graphics'))
        if model.partition('@')[0]=='nokia-808-rm807':
            import mesa_runtime
            start_command=mesa_runtime.start_command(start_command)
        from contextlib import nullcontext
        with studio_net.virtual_sim(name,model) if online else nullcontext() as port:
            run(*start_command,'start','--no-wait','--audio',sound.driver,'--gl',graphics,*graphics_rom,*(agent_flags or []))
            started=True
        if online:
            studio_live.notify('network',port)
            if agent_flags is not None:
                threading.Thread(target=access_point.service,args=(c,side,model,done,log,run),daemon=True).start()
            else:
                studio_live.notify('message','Add a packet data access point with APN internet.')
        ram=c.call({'op':'status'},10).get('ram')
        if not ram:raise ValueError('No framebuffer')
        deadline=time.monotonic()+5
        while not Path(ram).is_file() or os.stat(ram).st_size!=allocated*1024*1024:
            if time.monotonic()>deadline:raise RuntimeError('The engine could not allocate the selected phone RAM. Try Default.')
            time.sleep(.025)
        studio_live.notify('storage',studio_storage.defaults(side,internal,external))
        if controller and model.partition('@')[0]!='nokia-808-rm807':
            bt_device=BluetoothTransport(ram,controller.packet)
            controller.receive=bt_device.receive
        fb=ShmFb(c,ram);fb.frame.connect(frame);refresh=Refresh(fb.timer)
        if camera_type:
            try:camera93=camera_type(ram)
            except (OSError,ValueError,RuntimeError,AttributeError) as exc:
                print('Camera connection failed:',exc,file=log,flush=True)
        if model.partition('@')[0]=='nokia-n93-rm55':
            from hinge93 import Hinge
            hinge=Hinge(c)
            threading.Thread(target=hinge.monitor,args=(side/'serial.log',done),daemon=True).start()
        def live():return c.alive()
    sound.start()
    if sensor or camera93:
        print('STUDIO ["camera",true]',file=sys.stderr,flush=True)
        requests=QTimer()
        requests.timeout.connect(camera_request)
        requests.start(350)
    if installer:installer.start()
    if model.partition('@')[0]==studio_graphics.PUREVIEW:
        try:
            live_graphics=studio_graphics.LiveGraphics(c,done,notify)
            live_graphics.start()
        except (OSError,RuntimeError) as exc:
            live_graphics=None
            print('Live graphics unavailable:',exc,file=log,flush=True)
            notify('resource-message','Could not start live graphics controls.')
    if model.partition('@')[0] in studio_gravity.MODELS:
        gravity=studio_gravity.Gravity(c,model,done,notify)
        gravity.start()
    from studio_debug import DebugPort
    def debug_command(cmd,params):
        if model in old:
            with qmp_lock:reply=qmp.cmd(cmd,**params)
            if isinstance(reply,dict) and 'error' in reply:raise RuntimeError('QMP error')
            return reply.get('return',reply) if isinstance(reply,dict) else reply
        reply=c.call({'op':'qmp','cmd':cmd,'args':params},4)
        if not reply.get('ok'):raise RuntimeError('QMP error')
        return reply.get('return')
    debug=DebugPort(HERE/'build/ngage'/('sess-phone-'+name) if model in old else side,done,notify,debug_command)
    monitor=start_monitor()
    resource_command('resources-config',resource_options)
    t=threading.Thread(target=input_loop,daemon=True);t.start()
    guard=QTimer();guard.timeout.connect(lambda: app.quit() if done.is_set() else None);guard.start(100)
    watch=QTimer();watch.timeout.connect(lambda: app.quit() if not live() else None);watch.start(3000)
    app.exec()
finally:
    done.set()
    if live_graphics:live_graphics.changed.set()
    if gravity:gravity.changed.set()
    if scratch:scratch.cleanup()
    if sensor:sensor.cleanup()
    if camera93:camera93.cleanup()
    if network:network.close()
    try:
        if bt_device:
            if model in old:bt_device.close()
            else:bt_device.cleanup()
    finally:
        try:
            if controller:controller.close()
        finally:
            if started:stop()
    sound.close()
    if installer and installer.is_alive():installer.join(2)
    if installer:
        for path in side.glob('ifz_*.sis*'):
            if studio_live.TOKEN.fullmatch(path.name):path.unlink(missing_ok=True)
