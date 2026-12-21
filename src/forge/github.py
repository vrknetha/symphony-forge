"""Compatibility path for GitHub requests and their shared quota policy."""
from __future__ import annotations

import sys
from types import ModuleType

from forge.git import github as _canonical


def check_wait(cwd, slot=None, *, poll, item="", write_ci_pool=None):
    """Preserve the legacy check_wait signature by binding the workflow CI-pool writer."""
    if write_ci_pool is None:
        from forge.workflows import ci_pools

        write_ci_pool = ci_pools._write_ci_pool
    return _canonical.check_wait(cwd, slot, poll=poll, item=item, write_ci_pool=write_ci_pool)


class _GithubCompat(ModuleType):
    def __getattr__(self, name: str):
        return getattr(_canonical, name)

    def __setattr__(self, name: str, value) -> None:
        if name in self.__dict__:
            super().__setattr__(name, value)
        else:
            setattr(_canonical, name, value)

    def __delattr__(self, name: str) -> None:
        if name in self.__dict__:
            super().__delattr__(name)
        else:
            delattr(_canonical, name)

    def __dir__(self) -> list[str]:
        return sorted({*self.__dict__, *dir(_canonical)})


sys.modules[__name__].__class__ = _GithubCompat
