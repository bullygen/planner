"""Bounded native Ollama HTTP access to operator-configured LAN origins."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re
import socket
from urllib.parse import urlsplit

import httpx
from planner.errors import PlannerError

NETWORKS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
                                            'fc00::/7', '127.0.0.0/8', '::1/128')))
MAX_RESPONSE = 2 * 1024**2


def check_address(value):
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not any(address in network for network in NETWORKS):
        raise PlannerError('OLLAMA_ADDRESS_DENIED', 'Профиль Ollama требует адрес локальной сети или loopback')
    return str(address)


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    origin: str
    models: tuple[str, ...]
    num_thread: int | None = None
    num_batch: int | None = None
    use_mmap: bool | None = None

    @property
    def endpoint(self):
        return urlsplit(self.origin)

    def public(self):
        value = {'id': self.id, 'label': self.label, 'origin': self.origin}
        if self.inference_options():
            value['inference'] = self.inference_options()
        return value

    def inference_options(self):
        return {name: value for name, value in [('num_thread', self.num_thread), ('num_batch', self.num_batch), ('use_mmap', self.use_mmap)] if value is not None}

    @asynccontextmanager
    async def client(self):
        url = self.endpoint
        try:
            addresses = await asyncio.get_running_loop().getaddrinfo(url.hostname, url.port, type=socket.SOCK_STREAM)
            approved = [check_address(record[4][0]) for record in addresses]
            if not approved:
                raise OSError('empty address list')
        except OSError:
            raise PlannerError('OLLAMA_UNREACHABLE', 'Не удалось разрешить адрес настроенного сервера') from None
        # Resolve once. Connect only to the checked IP, preserving Host and TLS identity.
        base = httpx.URL(self.origin).copy_with(host=approved[0])
        async with httpx.AsyncClient(base_url=base, trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(45, connect=4, write=5, pool=4), headers={'Host': url.netloc, 'Accept-Encoding': 'identity'}) as client:
            yield Ollama(self, client)


def load_profiles(filename):
    if not filename:
        return {}
    try:
        with Path(filename).open('rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError()
        doc = json.loads(raw)
        if not isinstance(doc, dict) or set(doc) != {'profiles'} or not isinstance(doc['profiles'], list) or len(doc['profiles']) > 32:
            raise ValueError()
        profiles = {}
        for row in doc['profiles']:
            if (not isinstance(row, dict) or not {'id', 'origin'} <= row.keys() <= {'id', 'origin', 'label', 'models', 'inference'}
                    or not isinstance(row['id'], str) or not re.fullmatch('[a-zA-Z0-9_-]{1,64}', row['id']) or row['id'] in profiles):
                raise ValueError()
            if not isinstance(row['origin'], str) or len(row['origin']) > 512:
                raise ValueError()
            url = urlsplit(row['origin'])
            if (url.scheme not in {'http', 'https'} or not url.hostname or url.username is not None or url.password is not None
                    or url.path not in ('', '/') or url.query or url.fragment or not url.netloc.isascii()
                    or re.search(r'[\s%\\]', row['origin']) or url.port == 0):
                raise ValueError()
            models = row.get('models', [])
            label = row.get('label', row['id'])
            if (not isinstance(models, list) or len(models) > 256 or not isinstance(label, str) or not 1 <= len(label) <= 128
                    or any(not isinstance(name, str) or not 1 <= len(name) <= 256 for name in models)):
                raise ValueError()
            options = row.get('inference', {})
            if (not isinstance(options, dict) or set(options) - {'num_thread', 'num_batch', 'use_mmap'}
                    or 'use_mmap' in options and type(options['use_mmap']) is not bool
                    or any(type(options[key]) is not int or options[key] < 1 for key in ('num_thread', 'num_batch') if key in options)):
                raise ValueError()
            profiles[row['id']] = Profile(row['id'], label, url.scheme + '://' + url.netloc, tuple(models), **options)
        return profiles
    except (ValueError, TypeError, OSError, UnicodeError):
        raise PlannerError('OLLAMA_PROFILE_INVALID', 'Проверьте операторский файл профилей Ollama') from None


class Ollama:
    def __init__(self, profile, client):
        self.profile, self.client = profile, client

    async def request(self, path, body=None):
        try:
            async with self.client.stream('POST' if body is not None else 'GET', path, json=body,
                    extensions={'sni_hostname': self.profile.endpoint.hostname}) as response:
                if response.is_redirect:
                    raise PlannerError('OLLAMA_REDIRECT_DENIED', 'Настроенный endpoint вернул перенаправление')
                if not response.is_success:
                    raise PlannerError('OLLAMA_PROVIDER_ERROR', f'Ollama вернул HTTP {response.status_code}')
                if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Ожидался JSON без сжатия')
                content = bytearray()
                async for chunk in response.aiter_raw(chunk_size=65536):
                    if len(content) + len(chunk) > MAX_RESPONSE:
                        raise PlannerError('OLLAMA_RESPONSE_LIMIT', 'Ответ Ollama превышает лимит metadata')
                    content.extend(chunk)
            result = json.loads(content)
            if not isinstance(result, dict) or 'error' in result:
                raise ValueError()
            return result
        except PlannerError:
            raise
        except httpx.TimeoutException:
            raise PlannerError('OLLAMA_TIMEOUT', 'Истекло время ожидания ответа Ollama') from None
        except httpx.RequestError:
            raise PlannerError('OLLAMA_UNREACHABLE', 'Настроенный сервер Ollama недоступен') from None
        except (ValueError, UnicodeError, RecursionError):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Ollama вернул некорректный JSON') from None

    async def inventory(self):
        version = (await self.request('/api/version')).get('version')
        entries = (await self.request('/api/tags')).get('models')
        if not isinstance(version, str) or not isinstance(entries, list):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Нет версии Ollama или списка моделей')
        models = []
        for row in entries:
            if not isinstance(row, dict):
                raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Некорректная запись в списке моделей')
            name = row.get('model') or row.get('name')
            if not isinstance(name, str) or not name or len(name) > 256:
                raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'В списке моделей отсутствует имя')
            if self.profile.models and name not in self.profile.models:
                continue
            if name.endswith((':cloud', '-cloud')) or row.get('remote_model') or row.get('remote_host'):
                continue
            digest = row.get('digest')
            details = row.get('details') or {}
            if not isinstance(details, dict) or digest is not None and not isinstance(digest, str):
                raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Некорректное описание модели')
            models.append({'name': name, 'digest': digest, 'quantization': details.get('quantization_level'),
                           'parameter_size': details.get('parameter_size')})
        if len({row['name'] for row in models}) != len(models):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Повтор имени модели')
        return {'version': version, 'models': models}

    async def model(self, name, digest):
        inventory = await self.inventory()
        model = next((row for row in inventory['models'] if row['name'] == name), None)
        if model is None or model['digest'] != digest:
            raise PlannerError('OLLAMA_MODEL_CHANGED', 'Выбранная модель отсутствует или её digest изменился')
        info = await self.request('/api/show', {'model': name})
        if info.get('remote_model') or info.get('remote_host'):
            raise PlannerError('OLLAMA_CLOUD_MODEL_DENIED', 'Для LAN-профиля нужна локальная модель')
        capabilities = info.get('capabilities')
        if capabilities is not None and (not isinstance(capabilities, list) or any(not isinstance(x, str) for x in capabilities)):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Модель вернула некорректный список возможностей')
        return {**model, 'ollama_version': inventory['version'], 'capabilities': capabilities}

    async def chat(self, name, messages, tools=(), *, context_tokens=4096, output_tokens=256):
        value = await self.request('/api/chat', {'model': name, 'messages': messages, 'stream': False,
            'options': {'num_ctx': context_tokens, 'num_predict': output_tokens, 'temperature': 0, **self.profile.inference_options()}, **({'tools': tools} if tools else {})})
        message = value.get('message')
        if (value.get('model') != name or value.get('done') is not True or not isinstance(message, dict)
                or message.get('role') != 'assistant' or not isinstance(message.get('content', ''), str)):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Ответ не подтвердил модель и завершённое сообщение')
        usage = {key: value.get(key) for key in ('prompt_eval_count', 'eval_count', 'total_duration', 'load_duration', 'prompt_eval_duration', 'eval_duration')}
        if any(n is not None and (type(n) is not int or n < 0) for n in usage.values()):
            raise PlannerError('OLLAMA_PROTOCOL_ERROR', 'Некорректные счётчики ответа модели')
        return message, usage
