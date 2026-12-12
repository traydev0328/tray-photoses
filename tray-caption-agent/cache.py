"""현재 + 이전 + 다음 슬라이드 텍스트 캐시 (전환 시 즉시 전송하기 위해 미리 추출)."""
from __future__ import annotations

from typing import Callable


class SlideCache:
    def __init__(self, extract: Callable[[int], str], slide_count: Callable[[], int],
                 is_hidden: Callable[[int], bool] | None = None):
        self._extract = extract
        self._count = slide_count
        self._is_hidden = is_hidden or (lambda i: False)
        self._data: dict[int, str] = {}

    def text(self, index: int) -> str:
        if index not in self._data:
            self._data[index] = self._extract(index)
        return self._data[index]

    def _neighbor(self, index: int, step: int) -> int | None:
        n, i = self._count(), index + step
        while 1 <= i <= n:
            if not self._is_hidden(i):          # 숨김 슬라이드는 건너뜀
                return i
            i += step
        return None

    def triplet(self, index: int) -> tuple[str, str, str]:
        """(prev, current, next). 앞뒤 슬라이드도 미리 캐싱하고 윈도우 밖은 비운다."""
        p, n = self._neighbor(index, -1), self._neighbor(index, +1)
        keep = {i for i in (p, index, n) if i is not None}
        for k in list(self._data):
            if k not in keep:
                del self._data[k]
        return (self.text(p) if p else "", self.text(index), self.text(n) if n else "")

    def drop(self, index: int) -> None:
        """한 슬라이드의 캐시만 버린다 (OCR 결과가 늦게 도착했을 때)."""
        self._data.pop(index, None)

    def invalidate(self) -> None:
        self._data.clear()
