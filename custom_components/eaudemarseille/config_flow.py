"""Config flow for the Eau de Marseille integration."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.const import CONF_NAME, CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AuthenticationError, EauMarseilleClient
from .const import CONF_PRICE_PER_M3, DEFAULT_NAME, DOMAIN

_LOGGER = logging.getLogger(__name__)


class EauConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Eau de Marseille."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask for credentials and validate them against the SEMM API."""
        errors: dict[str, str] = {}

        if user_input is not None:
            client = EauMarseilleClient(
                user_input[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                session=async_create_clientsession(
                    self.hass, cookie_jar=aiohttp.CookieJar(unsafe=True)
                ),
            )
            try:
                contract_id = await client.get_contract_id()
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error connecting to SEMM API")
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(contract_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME) or DEFAULT_NAME,
                    data=user_input,
                )
            finally:
                await client.close()

        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_PRICE_PER_M3): vol.Coerce(float),
                vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )
