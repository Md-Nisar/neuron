# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Settings of the `neuron-data-gateway` process (ADR 0016, DG-01.03).

Separate from `Settings`: the gateway is its own process and never sees the API's settings,
and the API never sees the gateway's database credentials.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from neuron_agent import __version__
from neuron_agent.config.settings import Environment


class DataGatewaySettings(BaseSettings):
    """Environment-backed settings, prefix `APP_DATA_GATEWAY_`."""

    model_config = SettingsConfigDict(
        env_prefix="APP_DATA_GATEWAY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    name: str = "neuron-data-gateway"
    version: str = __version__
    env: Environment = Field(
        default="development", validation_alias=AliasChoices("APP_DATA_GATEWAY_ENV", "APP_ENV")
    )
    # Loopback unless set: only Neuron's API process should reach the gateway.
    host: str = "127.0.0.1"
    port: int = Field(default=8100, ge=1, le=65_535)
    log_level: str = "INFO"


@lru_cache
def get_data_gateway_settings() -> DataGatewaySettings:
    return DataGatewaySettings()
