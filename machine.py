"""Local build appliance. No services exposed outside loopback, no shared host disks."""
from pathlib import Path
import io, sys, os, subprocess as sp, socket, time, shlex
import paramiko
from studio import engine_disk
ROOT=Path(__file__).resolve().parent
VM=ROOT/'.local'/'vm'
STAGING=VM.with_name('engine-setup')
QEMU_PROGRAMS=('qemu-img.exe','qemu-system-x86_64.exe')

def qemu_folder():
    default=Path(os.environ['ProgramFiles'])/'qemu'
    if sys.platform=='win32' and not all((default/name).is_file() for name in QEMU_PROGRAMS):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\QEMU') as key:
                location=Path(winreg.QueryValueEx(key,'Install_Dir')[0])
            if location.is_absolute() and location.is_dir():
                return location
        except (OSError,TypeError):
            pass
    return default

Q=qemu_folder()
PORT=29135

def ready():
    return all((VM/name).is_file() for name in ('work.qcow2','debian.qcow2','seed.iso','studio','known_hosts'))

def prepare(folder):
    """Create a new installation's private keys, first-boot seed and writable disk."""
    import pycdlib
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization as s
    def key(name):
        p=folder/name
        if not p.exists():
            p.write_bytes(Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM,s.PrivateFormat.OpenSSH,s.NoEncryption()))
        k=s.load_ssh_private_key(p.read_bytes(),None)
        return k.public_key().public_bytes(s.Encoding.OpenSSH,s.PublicFormat.OpenSSH).decode()
    public=key('studio')
    host=key('host')
    (folder/'known_hosts').write_text(f'[127.0.0.1]:{PORT} {host}\n')
    user=('#cloud-config\nhostname: s60-lab\nusers:\n  - name: builder\n    shell: /bin/bash\n    lock_passwd: true\n'
          '    sudo: ["ALL=(ALL) NOPASSWD:ALL"]\n    ssh_authorized_keys:\n      - '+public+
          '\nssh_pwauth: false\ndisable_root: true\nssh_keys:\n  ed25519_private: |\n    '+
          (folder/'host').read_text().strip().replace('\n','\n    ')+'\n  ed25519_public: '+host+'\n')
    iso=pycdlib.PyCdlib()
    iso.new(interchange_level=3, joliet=3, rock_ridge='1.09',vol_ident='CIDATA')
    for n, data in [('user-data',user),('meta-data','instance-id: s60lab-01\nlocal-hostname: s60-lab\n')]:
        b=data.encode()
        iso.add_fp(io.BytesIO(b),len(b),iso_path='/'+n.replace('-','_').upper()+';1',rr_name=n,joliet_path='/'+n)
    iso.write(str(folder/'seed.iso'))
    iso.close()
    if not (folder/'work.qcow2').exists():
        sp.run([Q/'qemu-img.exe','create','-f','qcow2','-b','debian.qcow2','-F','qcow2','work.qcow2',f'{engine_disk.INITIAL_GIB}G'],check=True,cwd=folder)

def up():
    if not (VM/'work.qcow2').is_file():
        raise RuntimeError('Run Setup Engine.cmd before importing firmware. See docs/engine.md.')
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',PORT))==0: return
    from studio.memory import ENGINE_DEFAULT,engine_mb
    engine_disk.prepare_disk(VM,Q/'qemu-img.exe')
    launch(VM,engine_mb() or ENGINE_DEFAULT)

def launch(folder,memory,*,provision=False):
    # Only the empty staging appliance may download build dependencies.
    if provision and (folder!=STAGING or VM.exists() or folder.is_symlink() or folder.is_junction()):
        raise RuntimeError('Online setup requires a separate staging folder.')
    restrict='off' if provision else 'on'
    # Let WHPX deliver the guest's timer interrupts. With userspace APIC,
    # 1 ms sleeps can stretch to a full Windows timer tick (about 16 ms).
    # Retain the compatible WHPX and software paths on older hosts.
    cmd=[Q/'qemu-system-x86_64.exe','-name','Interfaz-Symbian-S60-Emulator','-machine','pc',
         '-accel','whpx,kernel-irqchip=on','-accel','whpx,kernel-irqchip=off','-accel','tcg,thread=multi',
         '-m',str(memory),'-smp','4','-display','none','-monitor','none','-serial','file:serial.log',
         '-no-reboot','-drive','file=work.qcow2,if=virtio,format=qcow2,discard=unmap',
         '-drive','file=seed.iso,format=raw,media=cdrom,readonly=on',
         '-nic',f'user,restrict={restrict},model=virtio-net-pci,hostfwd=tcp:127.0.0.1:{PORT}-:22']
    with (folder/'vm.log').open('wb') as out:
        p=sp.Popen(cmd,cwd=folder,stdin=sp.DEVNULL,stdout=out,stderr=out,creationflags=sp.CREATE_NO_WINDOW|sp.CREATE_NEW_PROCESS_GROUP|sp.NORMAL_PRIORITY_CLASS)
    (folder/'pid').write_text(str(p.pid))
    time.sleep(2)
    if p.poll() is not None: raise RuntimeError((folder/'vm.log').read_text(errors='replace')[-500:])
    print('VM',p.pid)
    return p

def connect(folder=None):
    if folder is None:
        folder=VM
    c=paramiko.SSHClient()
    c.load_host_keys(str(folder/'known_hosts'))
    c.connect('127.0.0.1',PORT,username='builder',pkey=paramiko.Ed25519Key.from_private_key_file(str(folder/'studio')),allow_agent=False,look_for_keys=False,timeout=6,banner_timeout=10)
    c.get_transport().sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    c.get_transport().set_keepalive(10)
    return c
def execute(c,cmd):
    stdin,out,err=c.exec_command(cmd)
    stdin.close()
    out.channel.set_combine_stderr(True)
    while b:=out.channel.recv(8192):
        sys.stdout.buffer.write(b)
        sys.stdout.buffer.flush()
    return out.channel.recv_exit_status()
if __name__=='__main__':
    args=sys.argv[1:]
    if args==['up']: up()
    else:
        with connect() as c:
            if args[0]=='send':
                with c.open_sftp() as sftp:sftp.put(args[1],args[2])
            else:sys.exit(execute(c,args[0]))
