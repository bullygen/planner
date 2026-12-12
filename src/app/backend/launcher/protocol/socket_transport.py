"""Private Unix socket transport for the existing signed launcher packets."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
import fcntl
import json
import logging
import os
from pathlib import Path
import socket
import socketserver
import stat
import struct
import threading

from planner.errors import PlannerError, error_name

MAX_REQUEST = 65536
MAX_RESPONSE = 1024 * 1024


def _read_exact(sock, count):
    content = bytearray()
    while len(content) < count:
        chunk = sock.recv(count - len(content))
        if not chunk:
            raise PlannerError('LAUNCH_PACKET_INCOMPLETE', 'Соединение закрылось до конца пакета')
        content.extend(chunk)
    return content


def _receive(sock, maximum):
    length, = struct.unpack('!I', _read_exact(sock, 4))
    if not 0 < length <= maximum:
        raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Размер сообщения вне допустимого диапазона')
    value = json.loads(_read_exact(sock, length))
    if not isinstance(value, dict):
        raise PlannerError('LAUNCH_PACKET_INVALID', 'Нужен объект JSON')
    return value


def _send(sock, value, maximum):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > maximum:
        raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Сообщение превышает допустимый размер')
    sock.sendall(struct.pack('!I', len(raw)) + raw)


class SocketLauncher:
    """Coordinator side. ContainerExecutor still signs requests and verifies receipts."""

    def __init__(self, policy, key, path):
        self.policy, self.key, self.path = policy, key, path

    def handle(self, packet):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(45)
                client.connect(str(self.path))
                _send(client, packet, MAX_REQUEST)
                reply = _receive(client, MAX_RESPONSE)
        except (OSError, ValueError) as exc:
            raise PlannerError('LAUNCH_TRANSPORT_UNCERTAIN', 'Нет подтверждённого ответа launcher') from exc
        if reply.get('ok') is True and isinstance(reply.get('receipt'), dict):
            return reply['receipt']
        code = reply.get('code')
        if not isinstance(code, str) or not error_name(code).startswith('LAUNCH_'):
            code = '0617_LAUNCH_RESPONSE_INVALID'
        raise PlannerError(code, str(reply.get('message', 'Некорректный ответ launcher')))


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            packet = _receive(self.request, MAX_REQUEST)
            response = {'ok': True, 'receipt': self.server.launcher.handle(packet)}
        except PlannerError as exc:
            response = {'ok': False, 'code': exc.code, 'message': exc.message}
        except (ValueError, OSError) as exc:
            response = {'ok': False, 'code': '0603_LAUNCH_PACKET_INVALID', 'message': type(exc).__name__}
        except Exception:
            logging.getLogger(__name__).exception('Launcher request failed')
            response = {'ok': False, 'code': '0628_LAUNCH_TRANSPORT_UNCERTAIN', 'message': 'Операция требует сверки состояния'}
        try:
            _send(self.request, response, MAX_RESPONSE)
        except OSError:
            # The durable attempt record remains authoritative when the peer disconnects.
            pass


class _Server(socketserver.UnixStreamServer):
    def __init__(self, path, launcher):
        self.launcher = launcher
        self.slots = threading.BoundedSemaphore(4)
        self.workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='aps-launcher')
        super().__init__(str(path), _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        def handle():
            try:
                self.finish_request(request, client_address)
            finally:
                self.shutdown_request(request)
                self.slots.release()
        self.workers.submit(handle)

    def server_close(self):
        super().server_close()
        self.workers.shutdown(wait=True)


@contextmanager
def listening(path, launcher):
    path = Path(path)
    if not path.is_absolute() or not path.name:
        raise PlannerError('LAUNCH_SOCKET_INVALID', 'Нужен абсолютный путь сокета launcher')
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise PlannerError('LAUNCH_SOCKET_INVALID', 'Сокету нужен личный каталог владельца с правами 0700')
    lock = os.open(str(path) + '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PlannerError('LAUNCH_SOCKET_BUSY', 'Другой launcher уже обслуживает этот сокет') from exc
        if os.path.lexists(path):
            entry = path.lstat()
            if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.geteuid():
                raise PlannerError('LAUNCH_SOCKET_INVALID', 'Путь уже занят другим файлом')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(2)
                if probe.connect_ex(str(path)) != errno.ECONNREFUSED:
                    raise PlannerError('LAUNCH_SOCKET_BUSY', 'Сокет занят')
            path.unlink()
        with _Server(path, launcher) as server:
            os.chmod(path, 0o600)
            inode = path.lstat().st_ino
            try:
                yield server
            finally:
                if os.path.lexists(path) and path.lstat().st_ino == inode:
                    path.unlink()
    finally:
        os.close(lock)
