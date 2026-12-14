"""Install the private code-server launcher on the rootless PPWMS host."""

import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

DEPLOY = Path(__file__).resolve().parent
sys.path.insert(0, str(DEPLOY))
from rootless import OCI, podman, pull_pinned, secret, store_file, store_json
from rootless_units import argument

CADDY = json.loads((DEPLOY / 'images.lock.json').read_text())['caddy']
ORIGIN = 'http://aps.localhost:8080'


def workspace(info):
    mounts = [m for m in info['Mounts'] if m['Destination'] == '/workspace'
              or m['Destination'].startswith('/workspace/')]
    if (not info['State']['Running'] or (info['Config']['Labels'] or {}).get('ppwms.managed') != 'true'
            or len(mounts) != 1 or mounts[0]['Destination'] != '/workspace'
            or mounts[0]['Type'] != 'bind' or not mounts[0]['RW']):
        raise ValueError('Нужен запущенный контейнер PPWMS с одним доступным для записи каталогом /workspace')
    root = Path(mounts[0]['Source'])
    if (not root.is_absolute() or root == Path('/') or root.resolve(strict=True) != root
            or root.stat().st_uid != os.getuid() or any(c in str(root) for c in ':,\n\r')):
        raise ValueError('Проверьте путь и владельца каталога PPWMS')
    return root


def active_wheels(root, experiment, revision):
    if not re.fullmatch(r'[\w-][\w.-]*', experiment):
        raise ValueError('Укажите имя эксперимента PPWMS')
    path = Path(experiment) / 'repository/build/container'
    # active points to an absolute path in the container's mount namespace.
    link = (root / path / 'active').readlink()
    if link.parent != Path('/workspace') / path / 'releases' or not re.fullmatch('[a-f0-9]{32}', link.name):
        raise ValueError('Проверьте активную установку APS в выбранном эксперименте')
    release = root / path / 'releases' / link.name
    wheels = release / 'wheels'
    if wheels.resolve(strict=True) != wheels or any(p.is_symlink() for p in wheels.iterdir()):
        raise ValueError('Каталог пакетов не должен содержать перенаправлений')
    receipt = json.loads((release / 'installation.json').read_text())
    if receipt['source_commit'] != revision or receipt['runtime']['status'] != 'passed':
        raise ValueError('Обновите APS и загрузите зависимости в PPWMS на той же ревизии')
    return wheels


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f'Нужен отдельный каталог владельца с режимом 0700: {path}')


def configure(shared, guest, state, name, image, slots):
    """Two filesystem views of the same workspace. Only the host controls launch policy."""
    if not OCI.fullmatch(image) or not 1 <= slots <= 128:
        raise ValueError('Проверьте образ и лимит редакторов')
    if max(len(os.fsencode(p / 'control.sock')) for p in (shared, guest)) >= 104:
        raise ValueError('Слишком длинный путь к сокету запуска IDE в каталоге PPWMS')
    private(shared)
    for folder in ('v', 's', 'b', 'routes'):
        private(shared / folder)
    key = secret(state / 'key')
    store_file(shared / 'key', key.read_text())
    digest = image.split('@sha256:')[1]
    # Existing signed generations keep their original image until stopped.
    previous = state / 'policy.json'
    images = json.loads(previous.read_text())['images'] if previous.exists() else {}
    images[digest] = image
    profile = dict(cpu_count=1, rss_bytes=768 * 1024**2, pids=128, wall_time_s=28800, tmpfs_bytes=64 * 1024**2)
    for directory, root in ((state, shared), (shared, guest)):
        store_json(directory / 'policy.json', dict(
            format_id='aps-workspace-launch-policy-1.0', volumes_root=str(root/'v'),
            socket_root=str(root/'s'), bootstrap_root=str(root/'b'), network=name,
            idle_timeout_s=1800, profiles={'cpu':profile}, images=images))
    store_json(shared/'coordinator.json', dict(policy=str(guest/'policy.json'), key_file=str(guest/'key'),
               socket=str(guest/'control.sock'), profile_id='cpu', environment_digest=digest, max_running=slots))
    return dict(shared_listener=True, root=str(guest/'routes'), socket_root=str(guest/'s'),
                bootstrap_root=str(guest/'b'), launcher_config=str(guest/'coordinator.json'),
                parent_origin=ORIGIN, origin_template='http://{workspace_id}.aps.localhost:8080')


def units(name, state, shared, python, address):
    """Only the editor network sees the API relay. No editor port is published."""
    def service(args, dependencies=''):
        return ('[Unit]\nDescription=APS code-server\n' + dependencies +
                '[Service]\nUMask=0077\nRestart=on-failure\nRestartSec=3\nExecStart=' +
                ' '.join(map(argument,args)) + '\n[Install]\nWantedBy=default.target\n')

    relay = name + '-api'
    sock = state/'relay/api.sock'
    if len(os.fsencode(sock)) >= 104 or any(c in str(sock) for c in ':%,\n\r'):
        raise ValueError('Для сокета API укажите короткий XDG_STATE_HOME')
    return {
        name+'.service':service([python,'-I','-m','aps_app.launcher','--policy',state/'policy.json',
                                 '--key-file',state/'key','--state',state/'ledger','--listen',shared/'control.sock']),
        relay+'.socket':f'[Socket]\nListenStream={sock}\nSocketMode=0600\n[Install]\nWantedBy=sockets.target\n',
        relay+'.service':f'[Service]\nExecStart=/usr/lib/systemd/systemd-socket-proxyd {address}:8080\n',
        name+'-relay.service': service(
            [shutil.which('podman') or '/usr/bin/podman','--remote=false','run','--rm','--pull=never',
             '--userns=keep-id',f'--user={os.getuid()}:{os.getgid()}',
             '--name',relay,'--network='+name,'--network-alias=aps.localhost','--read-only','--cap-drop=ALL',
             '--security-opt=no-new-privileges','--volume',f'{state}/relay:/private:ro,z',
             '--volume',f'{state}/Caddyfile:/etc/caddy/Caddyfile:ro,z',
             '--entrypoint','caddy',CADDY,'run','--config','/etc/caddy/Caddyfile','--adapter','caddyfile'],
            f'Requires={relay}.socket\nAfter={relay}.socket\n'),
    }


def activate(name, state, shared, python, address):
    private(state/'relay')
    store_file(state/'Caddyfile','{\n  admin off\n  auto_https off\n  persist_config off\n}\n'
               + ORIGIN + ' {\n  reverse_proxy unix//private/api.sock\n}\n')
    directory = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'systemd/user'
    for filename, text in units(name, state, shared, python, address).items():
        store_file(directory/filename, text)
    ctl = ['systemctl','--user']
    subprocess.run([*ctl,'daemon-reload'],check=True)
    services = [name+'-api.socket',name+'-relay.service',name+'.service']
    subprocess.run([*ctl,'enable',*services],check=True)
    subprocess.run([*ctl,'restart',*services],check=True)
    for _ in range(50):
        if (shared/'control.sock').is_socket() and (state/'relay/api.sock').is_socket():
            break
        time.sleep(.2)
    else:
        raise RuntimeError(f'Проверьте запуск IDE: journalctl --user -u {name}.service')
    for unit in services:
        subprocess.run([*ctl,'is-active','--quiet',unit],check=True)


PROBE = """import socket, time
for attempt in range(10):
    try:
        with socket.create_connection(('aps.localhost', 8080), timeout=2):
            break
    except OSError:
        if attempt == 9:
            raise
        time.sleep(1)
"""


def install(args):
    from ppwms_ide_image import prepare
    info = json.loads(podman('info','--format=json',capture=True))['host']
    if os.getuid()==0 or not info['security']['rootless'] or info['cgroupVersion']!='v2':
        raise ValueError('Выполните команду от владельца rootless Podman с cgroup v2')
    if not re.fullmatch(r'[\w][\w.-]*', args.container):
        raise ValueError('Укажите имя контейнера из podman ps')
    description, = json.loads(podman('container','inspect',args.container,capture=True))
    root = workspace(description)
    revision = subprocess.check_output(['git','-C',DEPLOY,'rev-parse','HEAD'],text=True).strip()
    wheels = active_wheels(root,args.experiment,revision)
    name = 'aps-ide-' + hashlib.sha256(os.fsencode(root / args.experiment)).hexdigest()[:12]
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state')/name
    private(state)
    shared = root / ('.'+name)
    guest = Path('/workspace') / shared.name
    container = wheels.parents[2]
    with (container/'service.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if active_wheels(root,args.experiment,revision) != wheels:
            raise ValueError('Изменилась активная установка. Повторите настройку')
        if podman('network','exists',name,check=False).returncode:
            podman('network','create','--internal','--driver','bridge',name)
        network, = json.loads(podman('network','inspect',name,capture=True))
        if not network.get('internal') or not network.get('dns_enabled') or network['driver']!='bridge':
            raise ValueError('Для IDE нужна внутренняя сеть Podman с DNS. Проверьте netavark и aardvark-dns')
        pull_pinned(CADDY)
        image, python = prepare(wheels,state,revision)
        gateway = configure(shared,guest,state,name,image,args.slots)
        activate(name,state,shared,python,args.address)
        private(container/'ide-podman')
        # The experiment is stopped. Test the relay from the editor's own network
        # before enabling this route in the next APS web process.
        podman('run','--rm','--pull=never','--network',name,'--read-only','--cap-drop=ALL',
               '--security-opt=no-new-privileges','--entrypoint','/opt/venv/bin/python',
               image,'-I','-c', PROBE)
        store_json(container/'ide-podman/gateway.json',gateway)
    print(f'Готова служба {name}. Нажмите «Старт» в PPWMS. Через SSH откройте {ORIGIN}/workbench/')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('container',help='Имя контейнера из podman ps')
    parser.add_argument('experiment',help='Имя эксперимента PPWMS')
    parser.add_argument('--address',type=ipaddress.IPv4Address,default='193.232.4.137')
    parser.add_argument('--slots',type=int,default=3,help='Лимит одновременно открытых IDE')
    try:
        install(parser.parse_args())
    except BlockingIOError:
        sys.exit('Остановите расчёты и APS кнопкой «Стоп» в PPWMS, оставьте сам контейнер запущенным')
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f'Не удалось настроить code-server. {error}')
