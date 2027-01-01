from __future__ import annotations

import logging

import admin_address
from config import config

logger = logging.getLogger(__name__)

SETTINGS_FILE = "search_server.json"
NOT_AN_ADDRESS = admin_address.not_an_address("your SearXNG server")


def setting() -> admin_address.AddressSetting:
    return admin_address.AddressSetting(config.data_dir, SETTINGS_FILE, NOT_AN_ADDRESS)


def checked_address(address: str) -> str:
    return admin_address.checked_address(address, NOT_AN_ADDRESS)


def address_from_environment() -> str:
    try:
        return checked_address(config.searxng_url)
    except ValueError as error:
        logger.warning("SEARXNG_URL is not used: %s", error)
        return ""


def address() -> str:
    return setting().address() or address_from_environment()
