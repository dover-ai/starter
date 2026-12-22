"""Ограничение частоты обращений с одного адреса.

Адрес хранится только в памяти процесса: на диск и в логи он не попадает.
Устаревшие адреса удаляются при следующем обращении.
При нескольких экземплярах приложения лимит действует на каждый отдельно:
это защита от случайного и простого злоупотребления, а не от распределённой атаки.
"""

import threading
import time
from collections import OrderedDict, deque

# Больше адресов в окне не храним: иначе поток с разных адресов исчерпает память.
MAX_KEYS = 50_000


class SlidingWindowLimiter:
    """Скользящее окно с постоянной в среднем стоимостью вызова.

    Адреса упорядочены по времени последнего принятого обращения, поэтому устаревшие
    всегда в начале: для очистки не нужно перебирать всю таблицу.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock=time.monotonic,
        max_keys: int = MAX_KEYS,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            now = self._clock()
            border = now - self.window
            self._drop_expired(border)

            hits = self._hits.get(key)
            if hits is None:
                if len(self._hits) >= self.max_keys:
                    # Таблица заполнена: новым адресам отказываем, уже известные обслуживаем.
                    return False
                hits = self._hits[key] = deque()

            while hits and hits[0] <= border:
                hits.popleft()
            if len(hits) >= self.limit:
                return False

            hits.append(now)
            self._hits.move_to_end(key)
            return True

    def _drop_expired(self, border: float) -> None:
        while self._hits:
            key, hits = next(iter(self._hits.items()))
            if hits and hits[-1] > border:
                return
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
