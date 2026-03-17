# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/plugins/framework/settings.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Mihai Criveti

Plugin settings adapter.

Provides a minimal settings facade for the plugin framework with
environment overrides used in tests.
"""

# Standard
import os
from typing import Any

# First-Party
from mcpgateway.config import settings as app_settings


def _env_flag(name: str, default: bool) -> bool:
    """Resolve boolean env flags with a safe default."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class PluginSettingsProxy:
    """Proxy settings for the plugin framework."""

    @property
    def plugins_enabled(self) -> bool:
        return _env_flag("PLUGINS_ENABLED", app_settings.plugins_enabled)

    @property
    def plugin_config_file(self) -> str:
        return os.getenv("PLUGIN_CONFIG_FILE", getattr(app_settings, "plugin_config_file", "plugins/config.yaml"))

    def __getattr__(self, name: str) -> Any:
        return getattr(app_settings, name)


settings = PluginSettingsProxy()

