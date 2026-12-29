"""Registry of available harness drivers with cached detection."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import asdict

from team_bot.harness.acp import AcpDriver
from team_bot.harness.base import HarnessDriver
from team_bot.harness.claude import ClaudeDriver
from team_bot.harness.codex import CodexDriver


class HarnessRegistry:
    """Holds driver instances and caches their status and catalog.

    Args:
        drivers: Drivers to register, in display order.
        ttl: Seconds to cache detection results.
        catalog_env: Optional lookup returning extra env vars (such as a shared
            account's ``ZCODE_HOME``) when probing a harness's model catalog.
    """

    def __init__(
        self,
        drivers: list[HarnessDriver],
        ttl: float = 60,
        *,
        catalog_env: Callable[[str], dict[str, str]] | None = None,
    ) -> None:
        """Registers ``drivers``."""
        self._drivers = {d.name: d for d in drivers}
        self._ttl = ttl
        self._catalog_env = catalog_env
        self._cache: tuple[float, list[dict]] | None = None
        self._lock = asyncio.Lock()

    def get(self, name: str) -> HarnessDriver | None:
        """Returns the driver named ``name``, if registered."""
        return self._drivers.get(name)

    def replace(self, driver: HarnessDriver) -> None:
        """Registers ``driver`` in place of the one with the same name."""
        self._drivers[driver.name] = driver
        self._cache = None

    def invalidate(self) -> None:
        """Clears the cached detection and catalog results."""
        self._cache = None

    def names(self) -> list[str]:
        """Returns registered driver names."""
        return list(self._drivers)

    async def describe(self, refresh: bool = False) -> list[dict]:
        """Returns status and catalog for every driver, cached for ``ttl``."""
        async with self._lock:
            if not refresh and self._cache and time.monotonic() - self._cache[0] < self._ttl:
                return self._cache[1]
            result = await asyncio.gather(
                *(self._describe(d, refresh=refresh) for d in self._drivers.values())
            )
            self._cache = (time.monotonic(), list(result))
            return self._cache[1]

    async def _describe(self, driver: HarnessDriver, *, refresh: bool = False) -> dict:
        status = await driver.detect()
        info = {"name": driver.name, "label": driver.label, **asdict(status)}
        info.update(
            models=[], efforts=[], default_model=None, default_effort=None, model_efforts={}
        )
        if status.available:
            try:
                if isinstance(driver, AcpDriver):
                    env = self._catalog_env(driver.name) if self._catalog_env else None
                    cat = await asyncio.wait_for(driver.catalog(env=env, refresh=refresh), 45)
                else:
                    cat = await asyncio.wait_for(driver.catalog(), 45)
                info.update(asdict(cat))
            except Exception as exc:  # noqa: BLE001 - shown to the user as detail
                info["detail"] = f"catalog unavailable: {exc}"
        return info


def default_registry(
    fake: bool = False,
    *,
    catalog_env: Callable[[str], dict[str, str]] | None = None,
) -> HarnessRegistry:
    """Builds the registry with the built-in drivers.

    Args:
        fake: Also register the scripted :class:`FakeDriver`.
        catalog_env: Optional lookup returning shared-account env vars for
            catalog probing.
    """
    from team_bot.harness.acp import known_acp_drivers

    drivers: list[HarnessDriver] = [ClaudeDriver(), CodexDriver(), *known_acp_drivers()]
    if fake:
        from team_bot.harness.fake import FakeDriver

        drivers.append(FakeDriver())
    return HarnessRegistry(drivers, catalog_env=catalog_env)
