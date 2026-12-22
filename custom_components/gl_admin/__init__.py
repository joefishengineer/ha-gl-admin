"""GL Admin: manage a GL.iNet 4.x router (clients, address reservations, any API call) from Home Assistant."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GlAdmin, GlError
from .const import (
    BACKUP_FOLDER,
    DOMAIN,
    SERVICE_ADD_RESERVATIONS,
    SERVICE_BACKUP_CONFIG,
    SERVICE_CLIENTS,
    SERVICE_LIST_RESERVATIONS,
    SERVICE_RAW_CALL,
    SERVICE_REMOVE_RESERVATIONS,
    SERVICE_UI_SOURCE,
)

CLIENTS_SCHEMA = vol.Schema({vol.Optional("online_only", default=False): cv.boolean})

ADD_SCHEMA = vol.Schema(
    {
        vol.Required("devices"): vol.All(
            cv.ensure_list,
            [
                vol.Schema(
                    {
                        vol.Required("mac"): cv.string,
                        vol.Required("ip"): cv.string,
                        vol.Optional("name", default=""): cv.string,
                        vol.Optional("extra"): dict,
                    }
                )
            ],
        ),
        vol.Optional("dry_run", default=False): cv.boolean,
    }
)

REMOVE_SCHEMA = vol.Schema(
    {
        vol.Required("macs"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("dry_run", default=False): cv.boolean,
    }
)

RAW_SCHEMA = vol.Schema(
    {
        vol.Required("module"): cv.string,
        vol.Required("method"): cv.string,
        vol.Optional("params"): dict,
    }
)

UI_SCHEMA = vol.Schema(
    {
        vol.Required("path"): cv.string,
        vol.Optional("find"): cv.string,
        vol.Optional("context", default=400): vol.All(int, vol.Range(min=0, max=4000)),
    }
)

SERVICES = (
    SERVICE_CLIENTS,
    SERVICE_LIST_RESERVATIONS,
    SERVICE_ADD_RESERVATIONS,
    SERVICE_REMOVE_RESERVATIONS,
    SERVICE_RAW_CALL,
    SERVICE_UI_SOURCE,
    SERVICE_BACKUP_CONFIG,
)

type GlConfigEntry = ConfigEntry[GlAdmin]


def _client(hass: HomeAssistant) -> GlAdmin:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("GL Admin is not set up")
    return entries[0].runtime_data


async def async_setup_entry(hass: HomeAssistant, entry: GlConfigEntry) -> bool:
    entry.runtime_data = GlAdmin(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )

    if hass.services.has_service(DOMAIN, SERVICE_CLIENTS):
        return True

    async def clients(call: ServiceCall) -> ServiceResponse:
        try:
            return {"clients": await _client(hass).async_clients(call.data["online_only"])}
        except GlError as err:
            raise HomeAssistantError(str(err)) from err

    async def list_reservations(call: ServiceCall) -> ServiceResponse:
        try:
            return {"reservations": await _client(hass).async_reservations()}
        except GlError as err:
            raise HomeAssistantError(str(err)) from err

    async def add_reservations(call: ServiceCall) -> ServiceResponse:
        try:
            return {
                "results": await _client(hass).async_add_reservations(
                    call.data["devices"], call.data["dry_run"]
                )
            }
        except GlError as err:
            raise HomeAssistantError(str(err)) from err

    async def remove_reservations(call: ServiceCall) -> ServiceResponse:
        try:
            return {
                "results": await _client(hass).async_remove_reservations(
                    call.data["macs"], call.data["dry_run"]
                )
            }
        except GlError as err:
            raise HomeAssistantError(str(err)) from err

    async def raw_call(call: ServiceCall) -> ServiceResponse:
        try:
            result = await _client(hass).async_call(
                call.data["module"], call.data["method"], call.data.get("params", {})
            )
        except GlError as err:
            raise HomeAssistantError(str(err)) from err
        return {"result": result}

    async def ui_source(call: ServiceCall) -> ServiceResponse:
        try:
            return await _client(hass).async_ui_source(
                call.data["path"], call.data.get("find"), call.data["context"]
            )
        except GlError as err:
            raise HomeAssistantError(str(err)) from err

    async def backup_config(call: ServiceCall) -> ServiceResponse:
        """Read-only: save the router's settings archive under /config/gl_backups/."""
        try:
            res = await _client(hass).async_backup_config()
        except GlError as err:
            raise HomeAssistantError(str(err)) from err
        if "data" not in res:
            return {"saved": False, "tried": res["tried"]}
        data = res["data"]
        folder = hass.config.path(BACKUP_FOLDER)
        path = os.path.join(folder, f"gl_{datetime.now().strftime('%Y%m%d_%H%M%S')}.tar.gz")

        def _write() -> None:
            os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)

        await hass.async_add_executor_job(_write)
        return {
            "saved": True,
            "file": path,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": res["source"],
            "tried": res["tried"],
        }

    reg = hass.services.async_register
    reg(DOMAIN, SERVICE_CLIENTS, clients, schema=CLIENTS_SCHEMA, supports_response=SupportsResponse.ONLY)
    reg(DOMAIN, SERVICE_LIST_RESERVATIONS, list_reservations, supports_response=SupportsResponse.ONLY)
    reg(DOMAIN, SERVICE_ADD_RESERVATIONS, add_reservations, schema=ADD_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    reg(DOMAIN, SERVICE_REMOVE_RESERVATIONS, remove_reservations, schema=REMOVE_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    reg(DOMAIN, SERVICE_RAW_CALL, raw_call, schema=RAW_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    reg(DOMAIN, SERVICE_BACKUP_CONFIG, backup_config, supports_response=SupportsResponse.ONLY)
    reg(DOMAIN, SERVICE_UI_SOURCE, ui_source, schema=UI_SCHEMA, supports_response=SupportsResponse.ONLY)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GlConfigEntry) -> bool:
    if len(hass.config_entries.async_loaded_entries(DOMAIN)) <= 1:
        for svc in SERVICES:
            hass.services.async_remove(DOMAIN, svc)
    return True
