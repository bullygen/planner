"""Явно включаемый сервером доступ без учётной записи; аудит и CSRF сохраняются."""

import hmac
import secrets

from aps_app.auth.auth import AuthStore
from planner.errors import PlannerError


class OpenAccessStore(AuthStore):
    """Любой подключившийся пользователь имеет права admin, без изменения users.

    Токен CSRF не является паролем: UI получает его через /api/session.
    Он защищает изменяющие browser-запросы вместе с проверкой Origin.
    """

    requires_login = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._csrf_token = secrets.token_urlsafe(32)

    def authenticate(self, token=None, *, minimum_role='viewer', csrf_token=None, mutation=False):
        if mutation and (not isinstance(csrf_token, str) or not hmac.compare_digest(csrf_token.encode(), self._csrf_token.encode())):
            raise PlannerError('CSRF_INVALID', 'Обновите страницу перед изменением проекта')
        return {'user_id': 'local:open-access', 'username': 'open-access', 'role': 'admin'}

    def session_response(self, token=None):
        return {'user': self.authenticate(), 'csrf_token': self._csrf_token, 'auth_required': False}

    def audit(self, actor, action, target, outcome='ok'):
        with self.database.transaction(write=True) as connection:
            self._audit(connection, 'open-access', action, target, outcome, actor_id='local:open-access')

    def _disabled(self, *args, **kwargs):
        raise PlannerError('AUTH_DISABLED', 'В этом режиме вход и управление учётными записями отключены')

    login = logout = create_user = change_password = set_access = delete_user = _disabled
    issue_token = tokens = revoke_token = authenticate_token = _disabled
