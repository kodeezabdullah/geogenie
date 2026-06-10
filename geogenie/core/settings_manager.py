# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie SettingsManager
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Typed wrapper around QgsSettings. Every key lives under the "geogenie/"
 namespace. Default output and pipeline paths are applied when a key is unset.
"""

from qgis.core import QgsSettings


class SettingsManager:
    """Read and write GeoGenie configuration through QgsSettings.

    All keys are stored under the "geogenie/" prefix. Methods are typed so the
    rest of the plugin never has to remember key names or default values.
    """

    namespace_prefix = "geogenie/"

    ai_mode_free = "free"
    ai_mode_own_key = "own_key"

    default_pipeline_save_path = "D:/GIS_Pipelines/"
    default_output_save_path = "D:/GIS_Outputs/"

    free_model_fallback_chain = [
        "google/gemma-4-31b-it:free",
        "nvidia/nemotron-3-super-120b-a12b:free",
        "openai/gpt-oss-120b:free",
        "qwen/qwen3-coder:free",
        "moonshotai/kimi-k2.6:free",
        "google/gemma-4-26b-a4b-it:free",
        "nvidia/nemotron-3-nano-30b-a3b:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "openai/gpt-oss-20b:free",
    ]

    def __init__(self):
        """Create the underlying QgsSettings handle."""
        self.settings = QgsSettings()

    def full_key(self, key_name):
        """Return the fully namespaced settings key for a short key name.

        :param key_name: Short key name without the namespace prefix.
        :type key_name: str

        :returns: The key prefixed with the GeoGenie namespace.
        :rtype: str
        """
        return self.namespace_prefix + key_name

    def get_ai_mode(self):
        """Return the configured AI mode, defaulting to free."""
        return self.settings.value(self.full_key("ai_mode"), self.ai_mode_free, type=str)

    def set_ai_mode(self, ai_mode_value):
        """Persist the AI mode ("free" or "own_key")."""
        self.settings.setValue(self.full_key("ai_mode"), ai_mode_value)

    def get_openrouter_api_key(self):
        """Return the stored OpenRouter API key, or an empty string."""
        return self.settings.value(self.full_key("openrouter_api_key"), "", type=str)

    def set_openrouter_api_key(self, openrouter_api_key_value):
        """Persist the OpenRouter API key."""
        self.settings.setValue(self.full_key("openrouter_api_key"), openrouter_api_key_value)

    def get_primary_model(self):
        """Return the configured primary model, defaulting to the first free model."""
        return self.settings.value(
            self.full_key("primary_model"),
            self.free_model_fallback_chain[0],
            type=str)

    def set_primary_model(self, primary_model_value):
        """Persist the selected primary model identifier."""
        self.settings.setValue(self.full_key("primary_model"), primary_model_value)

    def get_copernicus_username(self):
        """Return the stored Copernicus Data Space username."""
        return self.settings.value(self.full_key("copernicus_username"), "", type=str)

    def set_copernicus_username(self, copernicus_username_value):
        """Persist the Copernicus Data Space username."""
        self.settings.setValue(self.full_key("copernicus_username"), copernicus_username_value)

    def get_copernicus_password(self):
        """Return the stored Copernicus Data Space password."""
        return self.settings.value(self.full_key("copernicus_password"), "", type=str)

    def set_copernicus_password(self, copernicus_password_value):
        """Persist the Copernicus Data Space password."""
        self.settings.setValue(self.full_key("copernicus_password"), copernicus_password_value)

    def get_usgs_username(self):
        """Return the stored USGS Earth Explorer username."""
        return self.settings.value(self.full_key("usgs_username"), "", type=str)

    def set_usgs_username(self, usgs_username_value):
        """Persist the USGS Earth Explorer username."""
        self.settings.setValue(self.full_key("usgs_username"), usgs_username_value)

    def get_usgs_password(self):
        """Return the stored USGS Earth Explorer password."""
        return self.settings.value(self.full_key("usgs_password"), "", type=str)

    def set_usgs_password(self, usgs_password_value):
        """Persist the USGS Earth Explorer password."""
        self.settings.setValue(self.full_key("usgs_password"), usgs_password_value)

    def get_pipeline_save_path(self):
        """Return the pipeline save path, defaulting to D:/GIS_Pipelines/."""
        return self.settings.value(
            self.full_key("pipeline_save_path"),
            self.default_pipeline_save_path,
            type=str)

    def set_pipeline_save_path(self, pipeline_save_path_value):
        """Persist the pipeline save path."""
        self.settings.setValue(self.full_key("pipeline_save_path"), pipeline_save_path_value)

    def get_output_save_path(self):
        """Return the output save path, defaulting to D:/GIS_Outputs/."""
        return self.settings.value(
            self.full_key("output_save_path"),
            self.default_output_save_path,
            type=str)

    def set_output_save_path(self, output_save_path_value):
        """Persist the output save path."""
        self.settings.setValue(self.full_key("output_save_path"), output_save_path_value)
