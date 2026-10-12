"""Argon2id, непрозрачные sessions, CSRF, роли и login backoff в system storage."""

import fcntl
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import atomic_write

ROLE_LEVEL = {"viewer": 0, "planner": 1, "admin": 2}


class AuthStore:
    """Secrets находятся в /data/system и никогда не добавляются в MSB journal/project bundle."""

    requires_login = True

    def session_response(self, token):
        """Единый ответ UI; способ допуска выбирает серверная конфигурация."""
        return {'user': self.authenticate(token), 'csrf_token': self.csrf(token), 'auth_required': True}

    def __init__(self, data_root, *, session_seconds=28800, idle_seconds=3600, key=None):
        self.root = Path(data_root) / "system"
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        self.path = self.root / "auth.sqlite"
        self.hasher = PasswordHasher(type=Type.ID, time_cost=3, memory_cost=65536, parallelism=4)
        self.session_seconds, self.idle_seconds = session_seconds, idle_seconds
        key_file = self.root / "session.key"
        if key is None:
            # Lock защищает также чтение: O_EXCL в одиночку оставляет окно пустого файла.
            with (self.root / ".session-key.lock").open("a+b") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                if not key_file.exists():
                    atomic_write(key_file, secrets.token_bytes(64))
                key_file.chmod(0o600)
                key = key_file.read_bytes()
        if len(key) < 32:
            raise PlannerError("SESSION_KEY_INVALID", "Session key должен иметь не менее 32 bytes")
        self.key = key
        self.dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))
        with self.connect() as connection:
            connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,
                role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, username TEXT NOT NULL,
                created REAL NOT NULL, accessed REAL NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts (bucket TEXT PRIMARY KEY, failures INTEGER NOT NULL,
                blocked_until REAL NOT NULL, last_attempt REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, timestamp REAL NOT NULL,
                actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT, outcome TEXT NOT NULL);
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        """Короткая SQL транзакция; пароли никогда не попадают в параметры domain операций."""
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def audit(self, actor, action, target, outcome="ok"):
        """Audit содержит идентификаторы и исход, но не содержимое config/password/request body."""
        with self.connect() as connection:
            connection.execute("INSERT INTO audit(timestamp,actor,action,target,outcome) VALUES(?,?,?,?,?)",
                               (time.time(), actor, action, target, outcome))

    def users(self):
        """Admin view без hashes и sessions."""
        with self.connect() as connection:
            return [dict(row) for row in connection.execute("SELECT username,role,active,created FROM users ORDER BY username")]

    def create_user(self, username, password, role, *, bootstrap=False, actor="local-bootstrap"):
        """Первый admin создаётся локально/из Podman secret; последующие — авторизованным admin."""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username) or role not in ROLE_LEVEL:
            raise PlannerError("USER_INVALID", "Некорректные имя пользователя или роль")
        if not 12 <= len(password) <= 1024:
            raise PlannerError("PASSWORD_INVALID", "Пароль должен содержать от 12 до 1024 символов")
        hashed = self.hasher.hash(password)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if bootstrap and connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
                raise PlannerError("BOOTSTRAP_CLOSED", "Bootstrap уже выполнен")
            connection.execute("INSERT INTO users VALUES(?,?,?,1,?)", (username, hashed, role, time.time()))
        self.audit(actor, "create_user", username)

    def change_password(self, username, password, actor):
        """Смена пароля отзывает все старые sessions этого пользователя."""
        if not 12 <= len(password) <= 1024:
            raise PlannerError("PASSWORD_INVALID", "Пароль должен содержать от 12 до 1024 символов")
        with self.connect() as connection:
            updated = connection.execute("UPDATE users SET password_hash=? WHERE username=?", (self.hasher.hash(password), username))
            if updated.rowcount != 1:
                raise PlannerError("USER_NOT_FOUND", "Пользователь не найден")
            connection.execute("DELETE FROM sessions WHERE username=?", (username,))
        self.audit(actor, "change_password", username)

    def set_access(self, username, role, active, actor):
        """Изменение роли отзывает sessions; последний активный admin сохраняется."""
        if role not in ROLE_LEVEL or type(active) is not bool:
            raise PlannerError("USER_INVALID", "Нужны известная роль и логическое active")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            user = connection.execute("SELECT role,active FROM users WHERE username=?", (username,)).fetchone()
            if user is None:
                raise PlannerError("USER_NOT_FOUND", "Пользователь не найден")
            if user["role"] == "admin" and user["active"] and (role != "admin" or not active):
                count = connection.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
                if count <= 1:
                    raise PlannerError("LAST_ADMIN", "Нельзя отключить последнего активного администратора")
            connection.execute("UPDATE users SET role=?,active=? WHERE username=?", (role, int(active), username))
            connection.execute("DELETE FROM sessions WHERE username=?", (username,))
        self.audit(actor, "set_access", username)

    def audit_events(self, *, limit=200):
        """Ограниченная страница журнала администрирования без содержимого запросов."""
        with self.connect() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 1000)),))]

    def token_hash(self, value):
        """Случайный bearer token не сохраняется в SQLite в открытом виде."""
        return hmac.new(self.key, value.encode(), hashlib.sha256).hexdigest()

    def csrf(self, token):
        """Отдельная domain-separated HMAC для CSRF заголовка текущей session."""
        return hmac.new(self.key, b"csrf:" + token.encode(), hashlib.sha256).hexdigest()

    def login(self, username, password, address):
        """Общий ответ на неверные credentials; backoff по username и адресу клиента."""
        now = time.time()
        buckets = ("user:" + username[:64], "address:" + address)
        with self.connect() as connection:
            for bucket in buckets:
                entry = connection.execute("SELECT * FROM attempts WHERE bucket=?", (bucket,)).fetchone()
                if entry and entry["blocked_until"] > now:
                    raise PlannerError("LOGIN_THROTTLED", "Слишком много попыток входа; повторите позднее")
            user = connection.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        try:
            self.hasher.verify(user["password_hash"] if user else self.dummy_hash, password[:1025])
            valid = user is not None and user["active"] and len(password) <= 1024
        except VerificationError:
            valid = False
        if not valid:
            with self.connect() as connection:
                for bucket in buckets:
                    previous = connection.execute("SELECT failures,last_attempt FROM attempts WHERE bucket=?", (bucket,)).fetchone()
                    failures = previous["failures"] + 1 if previous and now - previous["last_attempt"] < 3600 else 1
                    wait = min(300., 2.**min(9, max(0, failures - 3))) if failures >= 3 else 0.
                    connection.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,?,?)", (bucket, failures, now + wait, now))
            self.audit(username[:64], "login", address, "denied")
            raise PlannerError("LOGIN_INVALID", "Неверное имя пользователя или пароль")
        token = secrets.token_urlsafe(48)
        with self.connect() as connection:
            connection.executemany("DELETE FROM attempts WHERE bucket=?", [(bucket,) for bucket in buckets])
            connection.execute("DELETE FROM sessions WHERE expires<? OR accessed<?", (now, now - self.idle_seconds))
            connection.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (self.token_hash(token), username, now, now, now + self.session_seconds))
        self.audit(username, "login", address)
        return {"token": token, "csrf_token": self.csrf(token), "user": {"username": username, "role": user["role"]}}

    def authenticate(self, token, *, minimum_role="viewer", csrf_token=None, mutation=False):
        """Единая server-side RBAC; скрытая кнопка UI не заменяет эту проверку."""
        now = time.time()
        if not token or len(token) > 256:
            raise PlannerError("AUTH_REQUIRED", "Нужен вход в систему")
        with self.connect() as connection:
            user = connection.execute("""SELECT u.username,u.role,u.active,s.expires,s.accessed FROM sessions s
                JOIN users u ON u.username=s.username WHERE s.token_hash=?""", (self.token_hash(token),)).fetchone()
            if user is None or not user["active"] or user["expires"] <= now or user["accessed"] < now - self.idle_seconds:
                raise PlannerError("AUTH_REQUIRED", "Сессия истекла; войдите снова")
            if ROLE_LEVEL[user["role"]] < ROLE_LEVEL[minimum_role]:
                raise PlannerError("ROLE_FORBIDDEN", "Недостаточно прав для операции")
            if mutation and (not csrf_token or not hmac.compare_digest(self.csrf(token), csrf_token)):
                raise PlannerError("CSRF_INVALID", "Запрос не подтвердил CSRF token")
            connection.execute("UPDATE sessions SET accessed=? WHERE token_hash=?", (now, self.token_hash(token)))
        return {"username": user["username"], "role": user["role"]}

    def logout(self, token):
        """Отозвать одну session; logout не меняет существующие jobs."""
        with self.connect() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash=?", (self.token_hash(token),))
