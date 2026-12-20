"""Authenticated encryption of the installation secrets, separate from scientific data."""

import base64
import hashlib
import json
import os
from pathlib import Path
import tarfile
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from aps_app.adapters.cli import CommandParser
from aps_app.launcher.protocol import load_key
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_write


def seal(directory, keyfile, files):
    aad = hashlib.sha256((directory / "manifest.json").read_bytes()).digest()
    key, nonce = load_key(keyfile), os.urandom(12)
    packet = {}
    for name, path in files.items():
        with Path(path).open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise PlannerError("BACKUP_SECRET_LIMIT", "Файл секрета превышает 1 MiB")
        packet[name] = base64.b64encode(data).decode("ascii")
    atomic_write(
        directory / "secrets.aesgcm", nonce + AESGCM(key).encrypt(nonce, json.dumps(packet).encode(), aad)
    )


def unseal(directory, keyfile, files):
    aad = hashlib.sha256((directory / "manifest.json").read_bytes()).digest()
    data = (directory / "secrets.aesgcm").read_bytes()
    packet = json.loads(AESGCM(load_key(keyfile)).decrypt(data[:12], data[12:], aad))
    if set(packet) != set(files):
        raise PlannerError("BACKUP_SECRETS_MISMATCH", "Набор секретов отличается от конфигурации восстановления")
    values = {name: base64.b64decode(raw, validate=True) for name, raw in packet.items()}
    for name, path in files.items():
        atomic_write(Path(path), values[name])


def seal_data(directory, keyfile):
    """Stream project files and the database, which can contain legacy local signing material."""
    raw = (directory / "manifest.json").read_bytes()
    roots = json.loads(raw)["trees"]
    nonce = os.urandom(12)
    cipher = Cipher(algorithms.AES(load_key(keyfile)), modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(b"aps-cold-tar-v1\0" + hashlib.sha256(raw).digest())
    with (directory / "data.tar.aesgcm").open("xb") as output:
        output.write(nonce)

        class Writer:
            def write(self, data):
                output.write(cipher.update(data))
                return len(data)

        with tarfile.open(fileobj=Writer(), mode="w|") as archive:
            for name in roots:
                archive.add(directory / name, arcname=name)
        output.write(cipher.finalize() + cipher.tag)
        output.flush()
        os.fsync(output.fileno())
    with tempfile.TemporaryDirectory(dir=directory.parent) as discarded:
        for name in roots:
            (directory / name).rename(Path(discarded) / name)


def unseal_data(directory, keyfile, destination):
    raw = (directory / "manifest.json").read_bytes()
    with (
        (directory / "data.tar.aesgcm").open("rb") as source,
        tempfile.TemporaryFile(dir=destination) as plain,
    ):
        length = os.fstat(source.fileno()).st_size
        if length < 28:
            raise PlannerError("BACKUP_INCOMPLETE", "Неполная резервная копия")
        nonce = source.read(12)
        source.seek(-16, os.SEEK_END)
        cipher = Cipher(algorithms.AES(load_key(keyfile)), modes.GCM(nonce, source.read(16))).decryptor()
        cipher.authenticate_additional_data(b"aps-cold-tar-v1\0" + hashlib.sha256(raw).digest())
        source.seek(12)
        remaining = length - 28
        while remaining:
            chunk = source.read(min(1024**2, remaining))
            if not chunk:
                raise PlannerError("BACKUP_INCOMPLETE", "Неполная резервная копия")
            plain.write(cipher.update(chunk))
            remaining -= len(chunk)
        plain.write(cipher.finalize())
        plain.seek(0)

        def private_tree(member, path):
            checked = tarfile.data_filter(member, path)
            if checked and (checked.isdir() or checked.isfile()):
                # Preserve PostgreSQL's 0700 data directory and Git executable bits.
                return checked.replace(mode=member.mode & 0o777)
            return checked

        with tarfile.open(fileobj=plain, mode="r|") as archive:
            archive.extractall(destination, filter=private_tree)
    atomic_write(destination / "manifest.json", raw)


def main():
    parser = CommandParser(description=__doc__)
    parser.add_argument("mode", choices=["seal", "unseal", "seal-data", "unseal-data"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("keyfile", type=Path)
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args()
    if args.mode != "seal-data" and not args.argument:
        parser.error("2551_BACKUP_DESTINATION_REQUIRED: Укажите файл или каталог назначения")
    try:
        if args.mode == "seal-data":
            seal_data(args.directory, args.keyfile)
        elif args.mode == "unseal-data":
            unseal_data(args.directory, args.keyfile, Path(args.argument))
        else:
            (seal if args.mode == "seal" else unseal)(args.directory, args.keyfile, json.loads(args.argument))
    except InvalidTag:
        raise SystemExit("1938_BACKUP_VERIFICATION_FAILED: Не удалось подтвердить целостность архива") from None


if __name__ == "__main__":
    main()
