"""Import Eau de Marseille consumption into Home Assistant statistics.

Runs entirely inside Home Assistant: instead of pushing data over the
WebSocket API (as the former standalone container did), it calls the recorder's
``async_add_external_statistics`` directly.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    clear_statistics,
    get_last_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

import aiohttp

from .api import EauMarseilleClient
from .const import CONF_PRICE_PER_M3, DEFAULT_NAME, DOMAIN, HISTORY_YEARS

_LOGGER = logging.getLogger(__name__)


def _statistic_id(contract_id: str, is_cost: bool = False) -> str:
    """Build the external statistic id (``eaudemarseille:<contract>``)."""
    suffix = "_cost" if is_cost else ""
    return f"{DOMAIN}:{contract_id}{suffix}"


def build_statistics(
    daily_data: list[dict],
    tz,
    price_per_m3: float | None = None,
) -> tuple[list[StatisticData], list[StatisticData]]:
    """Convert daily API data to HA statistics.

    ``daily_data`` is sorted oldest first, with keys ``dateReleve``,
    ``volumeConsoEnLitres`` and ``volumeConsoEnM3``.

    Returns ``(consumption_stats, cost_stats)``. ``sum`` is cumulative and must
    be offset by the caller for incremental syncs (see :func:`increment_sums`).
    """
    consumption_stats: list[StatisticData] = []
    cost_stats: list[StatisticData] = []
    consumption_sum = 0.0
    cost_sum = 0.0

    for entry in daily_data:
        if "volumeConsoEnLitres" not in entry or "volumeConsoEnM3" not in entry:
            _LOGGER.debug(
                "Skipping entry without consumption data: %s",
                entry.get("dateReleve", "?"),
            )
            continue
        date_str = entry["dateReleve"][:10]  # "YYYY-MM-DD"
        liters = float(entry["volumeConsoEnLitres"])
        m3 = float(entry["volumeConsoEnM3"])

        # Start of day in the local timezone (top of the hour, as required).
        start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)

        consumption_sum += liters
        consumption_stats.append(
            {"start": start, "state": liters, "sum": consumption_sum}
        )

        if price_per_m3 is not None:
            day_cost = m3 * price_per_m3
            cost_sum += day_cost
            cost_stats.append({"start": start, "state": day_cost, "sum": cost_sum})

    return consumption_stats, cost_stats


def increment_sums(
    stats: list[StatisticData], base_sum: float
) -> list[StatisticData]:
    """Offset every cumulative ``sum`` by ``base_sum`` (incremental sync)."""
    return [
        {"start": s["start"], "state": s["state"], "sum": s["sum"] + base_sum}
        for s in stats
    ]


class EauImporter:
    """Owns the API client for one config entry and imports statistics."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        session: aiohttp.ClientSession,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._api = EauMarseilleClient(
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
            session=session,
        )

    @property
    def _name(self) -> str:
        return self.entry.data.get(CONF_NAME) or DEFAULT_NAME

    @property
    def _price_per_m3(self) -> float | None:
        return self.entry.data.get(CONF_PRICE_PER_M3)

    @property
    def _tz(self):
        return dt_util.DEFAULT_TIME_ZONE

    async def async_close(self) -> None:
        await self._api.close()

    async def async_scheduled_sync(self, _now: datetime | None = None) -> None:
        """Callback wrapper for ``async_track_time_change``."""
        await self.async_sync()

    async def async_sync(self) -> None:
        """Import history on first run, otherwise sync new days."""
        try:
            contract_id = await self._api.get_contract_id()
            last = await self._get_last(contract_id)
            if last is None:
                await self._init(contract_id)
            else:
                await self._sync(contract_id, last)
        except Exception:  # noqa: BLE001 - log and retry on next schedule
            _LOGGER.exception("Eau de Marseille sync failed")

    async def async_reset(self) -> None:
        """Clear all statistics for this contract and re-import from scratch."""
        contract_id = await self._api.get_contract_id()
        instance = get_instance(self.hass)
        await instance.async_add_executor_job(
            clear_statistics,
            instance,
            [_statistic_id(contract_id), _statistic_id(contract_id, True)],
        )
        _LOGGER.info("Cleared statistics for contract %s", contract_id)
        await self._init(contract_id)

    # --- internal helpers -------------------------------------------------

    async def _get_last(
        self, contract_id: str, is_cost: bool = False
    ) -> dict | None:
        """Return the most recent statistic row, or None if none exists."""
        statistic_id = _statistic_id(contract_id, is_cost)
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, statistic_id, True, {"sum"}
        )
        rows = result.get(statistic_id)
        return rows[0] if rows else None

    @staticmethod
    def _last_day(row: dict, tz) -> datetime:
        """Extract the local day (00:00) of a statistic row."""
        raw = row["start"]
        if isinstance(raw, (int, float)):
            dt = dt_util.utc_from_timestamp(raw)
        else:
            dt = dt_util.parse_datetime(raw)
        return dt.astimezone(tz).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    def _save(
        self, contract_id: str, stats: list[StatisticData], is_cost: bool = False
    ) -> None:
        metadata: StatisticMetaData = {
            "mean_type": StatisticMeanType.NONE,
            "has_sum": True,
            "name": f"{self._name} (coût)" if is_cost else self._name,
            "source": DOMAIN,
            "statistic_id": _statistic_id(contract_id, is_cost),
            "unit_class": None if is_cost else "volume",
            "unit_of_measurement": "€" if is_cost else "L",
        }
        async_add_external_statistics(self.hass, metadata, stats)
        _LOGGER.info(
            "Imported %d %s statistics for %s",
            len(stats),
            "cost" if is_cost else "consumption",
            contract_id,
        )

    async def _init(self, contract_id: str) -> None:
        """First run: import up to HISTORY_YEARS of daily data."""
        _LOGGER.info("New contract %s, importing history...", contract_id)
        now = datetime.now()
        end = now.replace(hour=23, minute=59, second=59, microsecond=0)

        all_data: list[dict] = []
        for years_back in range(HISTORY_YEARS, 0, -1):
            start = (now - timedelta(days=365 * years_back)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            chunk_end = (
                end
                if years_back == 1
                else (now - timedelta(days=365 * (years_back - 1))).replace(
                    hour=23, minute=59, second=59, microsecond=0
                )
            )
            try:
                data = await self._api.get_daily_consumption(start, chunk_end)
                if data:
                    all_data.extend(data)
            except Exception:  # noqa: BLE001
                _LOGGER.warning("Failed to fetch year -%d", years_back, exc_info=True)

        if not all_data:
            _LOGGER.warning("No historical data found for %s", contract_id)
            return

        # Deduplicate by date (keep last occurrence), sort oldest first.
        seen = {entry["dateReleve"][:10]: entry for entry in all_data}
        all_data = [seen[k] for k in sorted(seen)]
        _LOGGER.info("Total: %d days of historical data", len(all_data))

        consumption, cost = build_statistics(
            all_data, self._tz, self._price_per_m3
        )
        self._save(contract_id, consumption)
        if cost:
            self._save(contract_id, cost, is_cost=True)

    async def _sync(self, contract_id: str, last: dict) -> None:
        """Incremental sync from the day after the last known statistic."""
        tz = self._tz
        last_day = self._last_day(last, tz)
        now = datetime.now(tz)

        if (now.date() - last_day.date()).days < 1:
            _LOGGER.debug("Up to date (last: %s)", last_day.date())
            return

        start = last_day + timedelta(days=1)
        end = now.replace(hour=23, minute=59, second=59, microsecond=0)

        data = await self._api.get_daily_consumption(start, end)
        if not data:
            _LOGGER.debug("No new data available")
            return
        _LOGGER.info("Fetched %d new day(s)", len(data))

        consumption, cost = build_statistics(data, tz, self._price_per_m3)
        consumption = increment_sums(consumption, last["sum"])
        self._save(contract_id, consumption)

        if cost:
            last_cost = await self._get_last(contract_id, is_cost=True)
            base = last_cost["sum"] if last_cost else 0.0
            cost = increment_sums(cost, base)
            self._save(contract_id, cost, is_cost=True)
