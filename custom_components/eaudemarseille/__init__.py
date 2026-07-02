"""Eau de Marseille integration for Home Assistant."""

from __future__ import annotations

import logging

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_change

from .const import DOMAIN, SYNC_HOURS
from .importer import EauImporter

_LOGGER = logging.getLogger(__name__)

SERVICE_RESET = "reset"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Eau de Marseille from a config entry."""
    session = async_create_clientsession(
        hass, cookie_jar=aiohttp.CookieJar(unsafe=True)
    )
    importer = EauImporter(hass, entry, session)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = importer

    # Run the first sync in the background once Home Assistant is ready.
    async def _initial_sync(_event=None) -> None:
        await importer.async_sync()

    if hass.state is CoreState.running:
        entry.async_create_background_task(
            hass, importer.async_sync(), "eaudemarseille_initial_sync"
        )
    else:
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _initial_sync)
        )

    # Scheduled daily syncs.
    for hour in SYNC_HOURS:
        entry.async_on_unload(
            async_track_time_change(
                hass, importer.async_scheduled_sync, hour=hour, minute=0, second=0
            )
        )

    entry.async_on_unload(importer.async_close)

    _register_reset_service(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    hass.data[DOMAIN].pop(entry.entry_id, None)
    if not hass.data[DOMAIN]:
        hass.services.async_remove(DOMAIN, SERVICE_RESET)
    return True


def _register_reset_service(hass: HomeAssistant) -> None:
    """Register the reset service (once)."""
    if hass.services.has_service(DOMAIN, SERVICE_RESET):
        return

    async def _handle_reset(_call: ServiceCall) -> None:
        for importer in list(hass.data.get(DOMAIN, {}).values()):
            await importer.async_reset()

    hass.services.async_register(DOMAIN, SERVICE_RESET, _handle_reset)
