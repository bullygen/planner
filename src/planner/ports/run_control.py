"""Кооперативное управление исполнителями; смысл физических команд здесь не задан."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RunControl:
    """check может прервать шаг; cancelled опрашивает внешний процесс; progress публикует состояние."""

    check: Callable
    cancelled: Callable
    progress: Callable

    def __call__(self):
        """Keep the callback interface used by tasks that only check for interruption."""
        return self.check()
