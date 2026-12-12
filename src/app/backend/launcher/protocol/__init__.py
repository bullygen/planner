"""Signed, bounded launcher messages. No user-provided paths or command strings."""

import hashlib
import hmac
import json
import math
import os
import re
import stat
import time
import uuid
from pathlib import Path

from planner.errors import PlannerError

CONTEXT = b'aps-launcher-request-1.0\0'
RESPONSE_CONTEXT = b'aps-launcher-response-1.0\0'
FIELDS = {'format_id', 'action', 'job_id', 'generation', 'request_sha256', 'environment_digest',
          'profile_id', 'volumes', 'limits', 'issued_at', 'expires_at', 'nonce'}


def bounded_json(path, maximum):
    with path.open('rb') as stream:
        content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Файл превышает допустимый размер')
    return json.loads(content)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def load_key(path):
    path = Path(path)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            mode = os.fstat(stream.fileno())
            if (not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) & 0o077
                    or mode.st_size > 128):
                raise ValueError('key permissions')
            value = stream.read(129).decode('ascii').strip()
    except (OSError, ValueError) as error:
        raise PlannerError('LAUNCH_KEY_INVALID', 'Ключ должен быть обычным файлом владельца с правами 0600') from error
    if not re.fullmatch('[a-f0-9]{64}', value):
        raise PlannerError('LAUNCH_KEY_INVALID', 'Нужен независимый случайный ключ из 32 bytes в hex')
    return bytes.fromhex(value)


def sign_request(payload, key):
    if not isinstance(key, bytes) or len(key) < 32:
        raise PlannerError('LAUNCH_KEY_INVALID', 'Слишком короткий ключ launcher')
    body = canonical(payload)
    if len(body) > 65536:
        raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Запрос launcher превышает 64 KiB')
    return {'payload': json.loads(body), 'signature': hmac.new(key, CONTEXT + body, hashlib.sha256).hexdigest()}


def verify_request(packet, key, *, now=None, max_ttl=60., clock_skew=5.):
    try:
        if not isinstance(packet, dict) or set(packet) != {'payload', 'signature'}:
            raise ValueError('packet')
        value = packet['payload']
        expected = sign_request(value, key)['signature']
        if not isinstance(packet['signature'], str) or not hmac.compare_digest(expected, packet['signature']):
            raise PlannerError('LAUNCH_AUTH_INVALID', 'Неверная подпись запроса launcher')
        if not isinstance(value, dict) or set(value) != FIELDS or value['format_id'] != 'aps-launcher-request-1.0':
            raise ValueError('fields')
        if value['action'] not in {'start', 'inspect', 'stop'}:
            raise ValueError('action')
        for field, pattern in [('job_id', '[a-f0-9]{32}'), ('nonce', '[a-f0-9]{32}'),
                ('request_sha256', '[a-f0-9]{64}'), ('environment_digest', '[a-f0-9]{64}'),
                ('profile_id', '[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')]:
            if not isinstance(value[field], str) or not re.fullmatch(pattern, value[field]):
                raise ValueError(field)
        if type(value['generation']) is not int or not 1 <= value['generation'] < 2**63:
            raise ValueError('generation')
        now = time.time() if now is None else now
        issued, expires = value['issued_at'], value['expires_at']
        if any(type(number) not in (int, float) or not math.isfinite(number) for number in (issued, expires)):
            raise ValueError('timestamps')
        if issued > now + clock_skew or expires <= now or not 0 < expires - issued <= max_ttl:
            raise PlannerError('LAUNCH_REQUEST_EXPIRED', 'Запрос истёк либо его часы/TTL не соответствуют политике')
        expected_volumes = {role: f'{value["job_id"]}.{value["generation"]}.{role}' for role in ('input', 'workspace')}
        if value['volumes'] != expected_volumes:
            raise ValueError('volume IDs')
        limits = value['limits']
        if (not isinstance(limits, dict) or set(limits) != {'cpu_count', 'rss_bytes', 'pids', 'wall_time_s'}
                or any(type(number) is not int or not 0 < number < 2**63 for number in limits.values())):
            raise ValueError('limits')
        return json.loads(canonical(value))
    except PlannerError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise PlannerError('LAUNCH_REQUEST_INVALID', 'Некорректный подписанный запрос launcher') from error


def attempt_identity(payload):
    """Authentication timestamps/nonces and control verbs do not change the attempt."""
    return digest({key: payload[key] for key in FIELDS - {'action', 'issued_at', 'expires_at', 'nonce'}})


def sign_response(request, receipt, key):
    value = {'format_id': 'aps-launcher-response-1.0', 'request_digest': digest(request), 'receipt': receipt}
    return {'payload': value, 'signature': hmac.new(key, RESPONSE_CONTEXT + canonical(value), hashlib.sha256).hexdigest()}


def verify_response(packet, request, key):
    try:
        value = packet['payload']
        expected = hmac.new(key, RESPONSE_CONTEXT + canonical(value), hashlib.sha256).hexdigest()
        if (set(packet) != {'payload', 'signature'} or not hmac.compare_digest(expected, packet['signature'])
                or set(value) != {'format_id', 'request_digest', 'receipt'}
                or value['format_id'] != 'aps-launcher-response-1.0' or value['request_digest'] != digest(request)
                or value['receipt']['identity'] != attempt_identity(request)):
            raise ValueError('identity or signature')
        return value['receipt']
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError('LAUNCH_RESPONSE_INVALID', 'Ответ launcher не соответствует подписанному запросу') from error


def send_request(launcher, binding, action, *, ttl):
    """Sign one attempt and verify that the receipt belongs to this request."""
    now = time.time()
    payload = {**binding, 'action': action, 'issued_at': now, 'expires_at': now + ttl, 'nonce': uuid.uuid4().hex}
    packet = launcher.handle(sign_request(payload, launcher.key))
    return verify_response(packet, payload, launcher.key)
