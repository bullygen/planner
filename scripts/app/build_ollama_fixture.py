"""Prepare the pinned small CPU model or the Ollama OCI fixture under local_check."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import Request, urlopen

BASE = 'https://dl-cdn.alpinelinux.org/alpine/v3.23/releases/x86_64/alpine-minirootfs-3.23.8-x86_64.tar.gz'
BASE_SHA = '56e2810205c17a5dff78cdd7b2c2af4ccdef16f18d765d5bb0f527438b136676'
MODEL_REGISTRY = 'https://registry.ollama.ai/v2/library/qwen2.5/'
MODEL_SHA = 'a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67'
PACKAGE = 'ollama=0.13.0-r0'
IMAGE = 'aps-ollama-cpu-0.13.0.oci.tar'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fetch(url, path, expected, maximum):
    if path.exists() and sha(path) == expected:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with urlopen(Request(url, headers={'User-Agent': 'aps-local-ollama-check'}), timeout=12) as response:
                while chunk := response.read(1024**2):
                    if stream.tell() + len(chunk) > maximum:
                        raise ValueError('2444_BUILD_ARTIFACT_TOO_LARGE: Artifact exceeded its declared size')
                    stream.write(chunk)
            stream.flush()
            if sha(temporary) != expected:
                raise ValueError('2443_BUILD_ARTIFACT_HASH: Unexpected artifact SHA-256')
            temporary.chmod(0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def model(output):
    store = output / 'models'
    blobs = store / 'blobs'
    blobs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as directory:
        manifest = Path(directory) / 'manifest.json'
        fetch(MODEL_REGISTRY + 'manifests/0.5b', manifest, MODEL_SHA, 8192)
        doc = json.loads(manifest.read_bytes())
        for ref in [doc['config'], *doc['layers']]:
            digest = ref['digest'].removeprefix('sha256:')
            target = blobs / ('sha256-' + digest)
            fetch(MODEL_REGISTRY + 'blobs/' + ref['digest'], target, digest, ref['size'])
            if target.stat().st_size != ref['size']:
                raise ValueError('2452_BUILD_MODEL_SIZE: Unexpected model blob size')
        selected = store / 'manifests/registry.ollama.ai/library/qwen2.5/0.5b'
        selected.parent.mkdir(parents=True, exist_ok=True)
        manifest.replace(selected)
    return {'model': 'qwen2.5:0.5b', 'manifest_sha256': MODEL_SHA, 'store': str(store)}


def apk_inventory(root):
    records = []
    for entry in (root / 'lib/apk/db/installed').read_text().split('\n\n'):
        fields = dict(line.split(':', 1) for line in entry.splitlines() if line[:2] in {'P:', 'V:', 'A:', 'L:', 'c:', 'C:'})
        if fields.get('P'):
            records.append({'name': fields['P'], 'version': fields['V'], 'architecture': fields['A'],
                            'license': fields.get('L'), 'aports_commit': fields.get('c'), 'apk_checksum': fields.get('C')})
    return records


def run_namespace(*cmd):
    subprocess.run(['rootlesskit', '--net=host', *map(str, cmd)], check=True)


def pack(rootfs, work, artifact):
    layout = work / 'layout'
    blobs = layout / 'blobs/sha256'
    blobs.mkdir(parents=True)

    def record(value, media_type):
        raw = json.dumps(value, separators=(',', ':'), sort_keys=True).encode()
        checksum = hashlib.sha256(raw).hexdigest()
        (blobs / checksum).write_bytes(raw)
        return {'mediaType': media_type, 'size': len(raw), 'digest': 'sha256:' + checksum}

    tar = ['tar', '--sort=name', '--mtime=@0', '--numeric-owner', '--owner=0', '--group=0']
    layer = work / 'layer.tar'
    subprocess.run([*tar, '-cf', layer, '-C', rootfs, '.'], check=True)
    compressed = work / 'layer.tar.gz'
    with compressed.open('wb') as stream:
        subprocess.run(['gzip', '-n', '-1', '-c', layer], stdout=stream, check=True)
    checksum = sha(compressed)
    size = compressed.stat().st_size
    compressed.rename(blobs / checksum)
    config = record({'architecture': 'amd64', 'os': 'linux',
        'config': {'User': '65534:65534', 'Entrypoint': ['/usr/bin/ollama'], 'Cmd': ['serve'],
            'Env': ['HOME=/tmp', 'OLLAMA_MODELS=/models', 'OLLAMA_NO_CLOUD=1', 'OLLAMA_HOST=0.0.0.0:11434',
                    'OLLAMA_NUM_PARALLEL=1', 'GOMAXPROCS=1']},
        'rootfs': {'type': 'layers', 'diff_ids': ['sha256:' + sha(layer)]},
        'history': [{'created_by': 'Alpine Linux CPU package ' + PACKAGE}]}, 'application/vnd.oci.image.config.v1+json')
    desc = record({'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.manifest.v1+json', 'config': config,
        'layers': [{'mediaType': 'application/vnd.oci.image.layer.v1.tar+gzip', 'digest': 'sha256:' + checksum,
                    'size': size}]}, 'application/vnd.oci.image.manifest.v1+json')
    desc['annotations'] = {'org.opencontainers.image.ref.name': 'aps-ollama-cpu:0.13.0'}
    (layout / 'index.json').write_text(json.dumps({'schemaVersion': 2, 'manifests': [desc]}))
    (layout / 'oci-layout').write_text('{"imageLayoutVersion":"1.0.0"}\n')
    subprocess.run([*tar, '-cf', artifact, '-C', layout, 'index.json', 'oci-layout', 'blobs'], check=True)
    return desc, blobs / checksum


def image(output):
    artifact = output / IMAGE
    installed = output / 'installed-rootfs'
    if artifact.exists() or installed.exists():
        raise ValueError('2455_BUILD_OUTPUT_OCCUPIED: Use a fresh output for a new image')
    with tempfile.TemporaryDirectory(dir=output) as directory:
        work = Path(directory)
        archive, root = work / 'alpine.tar.gz', work / 'rootfs'
        fetch(BASE, archive, BASE_SHA, 10 * 1024**2)
        root.mkdir()
        try:
            run_namespace('tar', '--numeric-owner', '-xzf', archive, '-C', root)
            (root / 'etc/apk/repositories').write_text(
                'https://dl-cdn.alpinelinux.org/alpine/v3.23/main\nhttps://dl-cdn.alpinelinux.org/alpine/v3.23/community\n')
            certs = root / 'etc/ssl/certs/ca-certificates.crt'
            original = certs.read_bytes()
            shutil.copyfile('/etc/ssl/certs/ca-certificates.crt', certs)
            shutil.copyfile('/etc/resolv.conf', root / 'etc/resolv.conf')
            run_namespace('chroot', root, '/sbin/apk', 'add', '--no-cache', 'libgcc=15.2.0-r2', 'libstdc++=15.2.0-r2', PACKAGE)
            packages = subprocess.check_output(['rootlesskit', '--net=host', 'chroot', root, '/sbin/apk', 'info', '-v'], text=True).splitlines()
            certs.write_bytes(original)
            (root / 'etc/resolv.conf').write_text('')
            (root / 'models').mkdir(exist_ok=True)
            for index in (root / 'var/cache/apk').glob('APKINDEX.*.tar.gz'):
                index.unlink()
            desc, layer = pack(root, work, work / IMAGE)
            staging = work / 'unpacked'
            staging.mkdir()
            # Verify the exported layer itself, then extract that layer for runc.
            with tarfile.open(work / IMAGE) as result, (work / 'verified.tgz').open('wb') as stream:
                with result.extractfile('blobs/sha256/' + layer.name) as content:
                    shutil.copyfileobj(content, stream)
            if sha(work / 'verified.tgz') != layer.name:
                raise ValueError('2453_BUILD_OCI_LAYER: OCI archive layer mismatch')
            run_namespace('tar', '--numeric-owner', '-xzf', work / 'verified.tgz', '-C', staging)
            if sha(root / 'usr/bin/ollama') != sha(staging / 'usr/bin/ollama'):
                raise ValueError('2454_BUILD_OLLAMA_CONTENT: Extracted Ollama does not match the package')
            staging.rename(installed)
            (work / IMAGE).rename(artifact)
        finally:
            # APK package ownership can include mapped subordinate IDs.
            if root.exists():
                run_namespace('rm', '-rf', '--', root)
        return {'file': str(artifact), 'sha256': sha(artifact), 'bytes': artifact.stat().st_size,
                'manifest': desc, 'packages': packages, 'base': BASE, 'base_sha256': BASE_SHA,
                'models_included': False, 'binary_sha256': sha(installed / 'usr/bin/ollama'),
                'inventory': apk_inventory(installed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('image', 'model'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text():
        parser.error('2480_CHECK_GUARD_REQUIRED: Use python3 scripts/local_check.py -- ...')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = image(output) if args.step == 'image' else model(output)
    (output / (args.step + '-receipt.json')).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
