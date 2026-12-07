#!/usr/bin/env python3
"""Operate isolated code-server containers on the local, system Docker Engine."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

DOCKER = ['docker', '--context', 'default']
BRIDGE = ['exec', '-i', '-w', '/opt/aps', 'aps', 'build/container/active/venv/bin/python',
          '-I', '-m', 'aps_app.workspaces.docker_bridge']
OWNER = 'io.aps.workspace.operator=local'
NETWORK = 'aps-editors'


def docker(*args, stdin=None, timeout=30):
    proc = subprocess.run([*DOCKER, *args], input=stdin, text=True, capture_output=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip()[:500] or f'Docker exited {proc.returncode}')
    return proc.stdout.strip()


def request(value):
    if (not isinstance(value, dict) or set(value) != {'id', 'action', 'workspace', 'generation'}
            or value['action'] not in ('start', 'stop', 'inspect')
            or any(not isinstance(value[k], str) or not re.fullmatch('[a-f0-9]{32}', value[k]) for k in ('workspace', 'id'))
            or type(value['generation']) != int or not 1 <= value['generation'] <= 2**31 - 1):
        raise ValueError('Некорректная заявка IDE')
    return value


def name(workspace, generation):
    return f'aps-ide-{workspace}-{generation}'


def mounts(workspace, generation):
    root = 'build/container/ide-docker/'
    return {'/workspace': (root + 'files/' + workspace, False),
            '/input': (root + f'inputs/{workspace}/{generation}', True),
            '/run/aps-ide': (root + f'sockets/{workspace}/{generation}', False),
            '/run/aps-connection': (root + f'bootstrap/{workspace}/{generation}', True)}


def arguments(workspace, generation, image):
    args = ['run', '-d', '--name', name(workspace, generation), '--label', OWNER,
            '--label', 'io.aps.workspace.id=' + workspace, '--label', 'io.aps.workspace.generation=' + str(generation),
            '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--init',
            '--cpus=1', '--memory=768m', '--memory-swap=768m', '--pids-limit=128', '--user=10001:10001',
            '--network', NETWORK, '--tmpfs', '/tmp:rw,nosuid,nodev,size=96m,mode=1777',
            '--env', 'APS_WORKSPACE_CONNECTION_FILE=/run/aps-connection/connection.json',
            '--env', 'HOME=/workspace/home', '--env', 'XDG_CACHE_HOME=/workspace/home/.cache',
            '--env', 'XDG_CONFIG_HOME=/workspace/home/.config', '--env', 'MPLCONFIGDIR=/tmp/matplotlib',
            '--log-opt', 'max-size=2m', '--log-opt', 'max-file=2']
    for target, (source, readonly) in mounts(workspace, generation).items():
        args += ['--mount', f'type=volume,source=aps-install,target={target},volume-subpath={source},volume-nocopy'
                 + (',readonly' if readonly else '')]
    return [*args, '--entrypoint', '/usr/bin/timeout', image, '--signal=TERM', '--kill-after=10s', '8h',
            '/opt/venv/bin/python', '-I', '-m', 'aps_app.workspaces.entrypoint',
            '--identity', f'{workspace}:{generation}', '--timeout', '120', '--idle', '1800']


def existing(workspace, generation):
    label = name(workspace, generation)
    ids = docker('ps', '-aq', '--no-trunc', '--filter', 'name=^/' + label + '$').splitlines()
    if not ids:
        return None
    data = json.loads(docker('inspect', ids[0]))[0]
    labels = data['Config']['Labels'] or {}
    if (data['Name'] != '/' + label or labels.get('io.aps.workspace.operator') != 'local'
            or labels.get('io.aps.workspace.id') != workspace or labels.get('io.aps.workspace.generation') != str(generation)):
        raise ValueError('Имя IDE занято другим контейнером')
    return data


def verify(data, workspace, generation, image):
    cfg = data['HostConfig']
    expected = mounts(workspace, generation)
    actual = {m['Target']: (m.get('VolumeOptions', {}).get('Subpath'), m.get('ReadOnly', False))
              for m in cfg.get('Mounts') or [] if m.get('Type') == 'volume' and m.get('Source') == 'aps-install'}
    if (data['Image'] != image or data['Config']['User'] != '10001:10001'
            or cfg['Privileged'] or cfg['Binds'] or cfg['Devices'] or cfg['CapAdd'] or cfg['PortBindings']
            or not cfg['ReadonlyRootfs'] or cfg['CapDrop'] != ['ALL'] or 'no-new-privileges' not in cfg['SecurityOpt']
            or cfg['NanoCpus'] != 10**9 or cfg['Memory'] != 768 * 1024**2 or cfg['MemorySwap'] != cfg['Memory']
            or cfg['PidsLimit'] != 128 or set(data['NetworkSettings']['Networks']) != {NETWORK}
            or len(cfg['Mounts']) != len(expected) or actual != expected):
        raise ValueError('Параметры контейнера IDE не прошли проверку')


def operate(value, image, records):
    workspace, generation, action = value['workspace'], value['generation'], value['action']
    record = records / workspace
    ledger = json.loads(record.read_text()) if record.exists() else 0
    legacy = type(ledger) is int
    latest, images = (ledger, {}) if legacy else (ledger['latest'], ledger['images'])
    key = str(generation)

    def remember(digest=None):
        if generation > latest or digest and key not in images:
            if digest:
                images[key] = digest
            temporary = record.with_suffix('.tmp')
            temporary.write_text(json.dumps({'latest': max(latest, generation), 'images': images}))
            temporary.replace(record)

    data = existing(workspace, generation)
    if action == 'stop':
        remember()
        if data:
            if data['State']['Running']:
                docker('stop', '--timeout', '8', data['Id'])
            docker('rm', data['Id'])
        return {'state': 'stopped'}
    if action == 'start' and not data:
        # A stopped/expired generation has an old gate. Only a new generation may start.
        if generation <= latest:
            return {'state': 'stopped'}
        running = docker('ps', '-q', '--filter', 'label=' + OWNER).splitlines()
        same = docker('ps', '-q', '--filter', 'label=' + OWNER, '--filter', 'label=io.aps.workspace.id=' + workspace)
        if len(running) >= 3 or same:
            raise ValueError('Исчерпан лимит IDE или предыдущее поколение ещё открыто')
        docker(*arguments(workspace, generation, image))
        data = existing(workspace, generation)
    if not data or not data['State']['Running']:
        if data:
            remember()
        return {'state': 'stopped'}
    expected = images.get(key, image)
    if legacy and latest == generation and data['Image'] != image:
        # Older ledgers stored only the generation. The original host invoked Docker
        # by immutable ID; independently confirm that it belongs to a local setup image.
        original = data['Image']
        if not re.fullmatch('sha256:[a-f0-9]{64}', original) or data['Config']['Image'] != original:
            raise ValueError('Не удалось подтвердить исходный образ IDE')
        tags = json.loads(docker('image', 'inspect', '--format', '{{json .RepoTags}}', original))
        if not any(re.fullmatch('aps-local-workspace:[a-f0-9]{40}-[a-f0-9]{12}', tag) for tag in tags or []):
            raise ValueError('Исходный образ IDE не принадлежит локальной установке')
        expected = original
    verify(data, workspace, generation, expected)
    remember(expected)
    return {'state': 'running', 'container_id': data['Id'], 'image': expected.removeprefix('sha256:')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    args = parser.parse_args()
    if not re.fullmatch('sha256:[a-f0-9]{64}', args.image):
        parser.error('Нужен локальный неизменяемый ID образа')
    lock = Path(os.environ['XDG_RUNTIME_DIR']) / 'aps-docker-ide.lock'
    records = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'aps-docker-ide/generations'
    records.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock.open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                raw = json.loads(docker(*BRIDGE, 'next'))
                if raw is None:
                    time.sleep(.5)
                    continue
                value = request(raw)
                try:
                    result = operate(value, args.image, records)
                except (ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    print(f"IDE {value['workspace']}: {error}", file=sys.stderr, flush=True)
                    result = {'state': 'error'}
                docker(*BRIDGE, 'reply', value['id'], stdin=json.dumps(result))
            except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
                print(str(error), file=sys.stderr, flush=True)
                time.sleep(3)


if __name__ == '__main__':
    main()
