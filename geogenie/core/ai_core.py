# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie AICore
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The AI core. Talks to OpenRouter to turn a plain English GIS task into a
 structured plan dictionary. Network calls only happen when the user asks for
 a plan; nothing here runs on startup. All requests are driven through a
 QThread worker so the QGIS UI never freezes.
"""

import json

import requests

from qgis.PyQt.QtCore import QThread, pyqtSignal

from .settings_manager import SettingsManager


class AICore:
    """Generate a structured GIS plan from a plain English prompt via OpenRouter.

    The class iterates the free model fallback chain defined in SettingsManager,
    moving on whenever a model is rate limited or otherwise fails. When the user
    runs in own_key mode the configured primary model is tried first with the
    stored API key applied for higher limits.
    """

    openrouter_chat_completions_url = "https://openrouter.ai/api/v1/chat/completions"
    request_timeout_seconds = 60

    intent_parsing_system_prompt = (
        "You are a senior GIS and remote sensing expert that converts a plain "
        "English geospatial task into a single structured plan. You must reply "
        "with ONLY a JSON object and nothing else: no prose, no explanation, no "
        "markdown code fences.\n"
        "\n"
        "The JSON object must contain exactly these keys:\n"
        "  source: the primary data source name as a string\n"
        "  area: the area of interest described as a string\n"
        "  time_intent: a short human description of the time window as a string\n"
        "  offset_days: integer days to step back from today as the window end\n"
        "  cloud_cover_max: integer maximum acceptable cloud cover percent\n"
        "  analysis: a list of analysis operation names\n"
        "  osm_layers: a list of OpenStreetMap layer names to pull\n"
        "  export: a list of export output names\n"
        "  schedule: a string describing any recurring schedule, or \"none\"\n"
        "  pipeline_name: a short snake_case name for the reusable pipeline\n"
        "  estimated_size_mb: integer estimated download size in megabytes\n"
        "  estimated_time_min: integer estimated processing time in minutes\n"
        "\n"
        "Smart source selection rules, apply the best match to the source key:\n"
        "  DEM or elevation tasks use ASTER\n"
        "  flood tasks use Sentinel-1 SAR\n"
        "  vegetation or NDVI tasks use Sentinel-2\n"
        "  urban or land use land cover tasks use Landsat-8\n"
        "  fire tasks use MODIS FIRMS\n"
        "  rainfall tasks use CHIRPS\n"
        "  administrative boundary tasks use GADM\n"
        "  building or road tasks use OSM via osmnx\n"
        "\n"
        "When a value is not implied by the task choose a sensible default. Use "
        "an empty list when a list key has no entries. Use \"none\" for schedule "
        "when the task is one off."
    )

    required_plan_keys = [
        "source",
        "area",
        "time_intent",
        "offset_days",
        "cloud_cover_max",
        "analysis",
        "osm_layers",
        "export",
        "schedule",
        "pipeline_name",
        "estimated_size_mb",
        "estimated_time_min",
    ]

    all_models_failed_message = (
        "All free models unavailable. Add an OpenRouter API key in Settings for "
        "higher limits.")

    def __init__(self, settings_manager=None):
        """Construct the AI core.

        :param settings_manager: Optional shared SettingsManager. A new one is
            created when none is supplied.
        :type settings_manager: SettingsManager
        """
        if settings_manager is None:
            self.settings_manager = SettingsManager()
        else:
            self.settings_manager = settings_manager

    def build_model_attempt_order(self):
        """Return the ordered list of model identifiers to attempt.

        In own_key mode the configured primary model is placed first, followed by
        the free fallback chain with the primary model removed if it appears
        there too. In free mode the free fallback chain is returned unchanged.

        :returns: Model identifiers in the order they should be attempted.
        :rtype: list
        """
        free_chain = list(self.settings_manager.free_model_fallback_chain)
        if self.settings_manager.get_ai_mode() != SettingsManager.ai_mode_own_key:
            return free_chain

        primary_model = self.settings_manager.get_primary_model()
        attempt_order = [primary_model]
        for model_identifier in free_chain:
            if model_identifier != primary_model:
                attempt_order.append(model_identifier)
        return attempt_order

    def call_openrouter(self, model, messages):
        """Send a single chat completion request to OpenRouter and return the text.

        The stored OpenRouter API key is attached as a bearer token only when the
        plugin is in own_key mode and a key is present. Free mode sends no key.

        :param model: The OpenRouter model identifier to call.
        :type model: str
        :param messages: Chat messages in the OpenRouter request format.
        :type messages: list

        :returns: The assistant message content as text.
        :rtype: str

        :raises requests.HTTPError: When the response status is an error.
        :raises ValueError: When the response body has no message content.
        """
        request_headers = {"Content-Type": "application/json"}
        if self.settings_manager.get_ai_mode() == SettingsManager.ai_mode_own_key:
            openrouter_api_key = self.settings_manager.get_openrouter_api_key()
            if openrouter_api_key:
                request_headers["Authorization"] = "Bearer " + openrouter_api_key

        request_body = {"model": model, "messages": messages}

        http_response = requests.post(
            self.openrouter_chat_completions_url,
            headers=request_headers,
            json=request_body,
            timeout=self.request_timeout_seconds)
        http_response.raise_for_status()

        response_payload = http_response.json()
        choices = response_payload.get("choices", [])
        if not choices:
            raise ValueError("OpenRouter response contained no choices.")
        message_content = choices[0].get("message", {}).get("content", "")
        if not message_content:
            raise ValueError("OpenRouter response contained no message content.")
        return message_content

    def extract_plan_dictionary(self, response_text):
        """Parse a plan dictionary out of raw model response text.

        Markdown code fences are stripped, the substring from the first opening
        brace to the last closing brace is taken, and the result is parsed as
        JSON. The presence of every required key is then validated.

        :param response_text: The raw text returned by the model.
        :type response_text: str

        :returns: The validated plan dictionary.
        :rtype: dict

        :raises ValueError: When no JSON object is found, JSON parsing fails, or
            a required key is missing.
        """
        cleaned_text = response_text.strip()
        if cleaned_text.startswith("```"):
            cleaned_text = cleaned_text.replace("```json", "", 1)
            cleaned_text = cleaned_text.replace("```", "")
            cleaned_text = cleaned_text.strip()

        first_brace_index = cleaned_text.find("{")
        last_brace_index = cleaned_text.rfind("}")
        if first_brace_index == -1 or last_brace_index <= first_brace_index:
            raise ValueError(
                "The model did not return a JSON object. Raw response: "
                + response_text[:300])

        json_text = cleaned_text[first_brace_index:last_brace_index + 1]
        try:
            plan_dictionary = json.loads(json_text)
        except json.JSONDecodeError as decode_error:
            raise ValueError(
                "The model returned text that is not valid JSON: "
                + str(decode_error))

        missing_keys = []
        for required_key in self.required_plan_keys:
            if required_key not in plan_dictionary:
                missing_keys.append(required_key)
        if missing_keys:
            raise ValueError(
                "The plan is missing required keys: " + ", ".join(missing_keys))

        return plan_dictionary

    def generate_plan(self, user_prompt, model_switched_callback=None):
        """Generate a validated plan dictionary from a user prompt.

        Each model in the attempt order is tried in turn. HTTP 429 rate limits
        and any other exception cause the next model to be tried. When every
        model has failed a clear exception is raised pointing the user at the
        Settings API key.

        :param user_prompt: The plain English GIS task from the user.
        :type user_prompt: str
        :param model_switched_callback: Optional callable invoked with each model
            identifier as it is attempted, used to report progress to the UI.
        :type model_switched_callback: callable

        :returns: The validated plan dictionary.
        :rtype: dict

        :raises RuntimeError: When every model in the attempt order fails.
        """
        messages = [
            {"role": "system", "content": self.intent_parsing_system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        for model_identifier in self.build_model_attempt_order():
            if model_switched_callback is not None:
                model_switched_callback(model_identifier)
            try:
                response_text = self.call_openrouter(model_identifier, messages)
                return self.extract_plan_dictionary(response_text)
            except requests.HTTPError:
                continue
            except Exception:
                continue

        raise RuntimeError(self.all_models_failed_message)


class PlanWorker(QThread):
    """Run AICore.generate_plan on a background thread.

    The QGIS main thread stays responsive while the network round trips happen.
    Results and failures are delivered through signals. The model_switched
    signal fires for every model the worker attempts so the UI can show which
    model is currently being tried.
    """

    finished = pyqtSignal(dict)
    error = pyqtSignal(str)
    model_switched = pyqtSignal(str)

    def __init__(self, user_prompt, ai_core=None, parent=None):
        """Construct the worker.

        :param user_prompt: The plain English GIS task to plan for.
        :type user_prompt: str
        :param ai_core: Optional shared AICore. A new one is created when none
            is supplied.
        :type ai_core: AICore
        """
        super(PlanWorker, self).__init__(parent)
        self.user_prompt = user_prompt
        if ai_core is None:
            self.ai_core = AICore()
        else:
            self.ai_core = ai_core

    def run(self):
        """Generate the plan and emit either finished or error.

        The model_switched signal is emitted from the worker thread for each
        model attempted. Every failure is converted into an error signal so the
        UI can surface it in the Log tab.
        """
        try:
            plan_dictionary = self.ai_core.generate_plan(
                self.user_prompt,
                model_switched_callback=self.model_switched.emit)
            self.finished.emit(plan_dictionary)
        except Exception as generation_error:
            self.error.emit(str(generation_error))
