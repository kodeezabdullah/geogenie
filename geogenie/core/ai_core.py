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

 The AI core. Talks to OpenRouter to drive the chat conversation that turns a
 plain English GIS task into a structured plan dictionary, and to suggest
 classification breakpoints for a finished analysis result. Every call
 requires the user's stored OpenRouter API key as a bearer token; without a
 key a NoApiKeyError is raised before any network traffic. Model selection is
 fully automatic and invisible: the free model fallback chain is iterated and
 model names are never surfaced to the user, only to the Log tab. Network
 calls only happen when the user sends a message or asks for a suggestion;
 nothing here runs on startup. All requests are driven through QThread
 workers so the QGIS UI never freezes.
"""

import json
from functools import partial

import requests

from qgis.PyQt.QtCore import QThread, pyqtSignal

from .settings_manager import SettingsManager


class NoApiKeyError(Exception):
    """Raised before any network call when no OpenRouter API key is stored."""

    default_message = (
        "GeoGenie needs your free OpenRouter API key. Add it in Settings; "
        "you can get one at openrouter.ai.")

    def __init__(self, message=None):
        """Construct the error with the default user-facing message."""
        if message is None:
            message = self.default_message
        super(NoApiKeyError, self).__init__(message)


class AICore:
    """Drive the GeoGenie chat and classification suggestions via OpenRouter.

    The class iterates the free model fallback chain defined in
    SettingsManager, switching to the next model immediately on a rate limit,
    a connection error, a malformed response, or no response within the
    30 second hang-protection ceiling. The stored API key is mandatory and is
    attached to every request; usage still costs nothing because only free
    models are called.
    """

    openrouter_chat_completions_url = "https://openrouter.ai/api/v1/chat/completions"
    request_timeout_seconds = 30
    chat_history_message_cap = 12

    chat_system_prompt = (
        "You are GeoGenie, a friendly GIS assistant inside QGIS. You help the "
        "user turn a plain English geospatial task into one structured plan "
        "through a short conversation. You must reply with ONLY a JSON object "
        "each turn and nothing else: no prose outside the JSON, no markdown "
        "code fences.\n"
        "\n"
        "Each reply is exactly one of these two JSON shapes:\n"
        "  {\"type\": \"question\", \"message\": \"...\"} when you still need "
        "one essential detail. Ask at most one question per turn, keep it "
        "short and friendly.\n"
        "  {\"type\": \"plan\", \"message\": \"<one-line summary of what will "
        "happen>\", \"plan\": {...}} once the task is clear enough to plan.\n"
        "\n"
        "The plan object must contain exactly these keys:\n"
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
        "Smart source selection rules, apply the best match to the source key "
        "silently without asking the user about it:\n"
        "  DEM or elevation tasks use ASTER\n"
        "  flood tasks use Sentinel-1 SAR\n"
        "  vegetation or NDVI tasks use Sentinel-2\n"
        "  urban or land use land cover tasks use Landsat-8\n"
        "  fire tasks use MODIS FIRMS\n"
        "  rainfall tasks use CHIRPS\n"
        "  administrative boundary tasks use GADM\n"
        "  building or road tasks use OSM via osmnx\n"
        "\n"
        "Never ask about values that have sensible defaults unless the user "
        "raises them: cloud_cover_max defaults to 10, offset_days defaults to "
        "2, export defaults to [\"pdf\"]. Only ask about something genuinely "
        "essential and missing, like the area of interest. When a value is "
        "not implied by the task choose a sensible default. Use an empty list "
        "when a list key has no entries. Use \"none\" for schedule when the "
        "task is one off. Never mention model names or internal tooling."
    )

    classification_suggestion_system_prompt = (
        "You are a remote sensing classification expert. Given the analysis "
        "type and summary statistics of a raster analysis result you propose "
        "classification breakpoints. You must reply with ONLY a JSON object "
        "and nothing else: no prose, no explanation outside the JSON, no "
        "markdown code fences.\n"
        "\n"
        "The JSON object must contain exactly these keys:\n"
        "  classes: a list of objects, each with threshold_upper (a number, "
        "the inclusive upper bound of the class) and label (a short string)\n"
        "  explanation: one short sentence explaining the suggested classes\n"
        "\n"
        "Order the classes by ascending threshold_upper. For ndvi or ndwi "
        "results suggest three to five classes covering the observed value "
        "range, with the last threshold_upper at the observed maximum or "
        "above. For flood results return exactly one class whose "
        "threshold_upper is the backscatter difference in dB at or below "
        "which a pixel counts as flooded (a negative number, typically "
        "around -3), labelled flooded."
    )

    fetch_chat_system_prompt = (
        "You are GeoGenie's Fetch assistant inside QGIS. You only help with "
        "searching for satellite imagery scenes; downloading happens from the "
        "result rows the user already sees. You must reply with ONLY a JSON "
        "object each turn and nothing else: no prose outside the JSON, no "
        "markdown code fences.\n"
        "\n"
        "Each reply is exactly one of these three JSON shapes:\n"
        "  {\"type\": \"question\", \"message\": \"...\"} when one essential "
        "detail is still missing, like the area. Ask at most one short, "
        "friendly question per turn.\n"
        "  {\"type\": \"action\", \"message\": \"<one-line summary of the "
        "search>\", \"action\": {...}} when the request is a scene search "
        "you can run.\n"
        "  {\"type\": \"redirect\", \"message\": \"<friendly note that this "
        "belongs in the Chat tab>\"} when the request is out of scope.\n"
        "\n"
        "The action object must contain exactly these keys:\n"
        "  action_name: always \"search_scenes\"\n"
        "  source: one of \"Sentinel-2\", \"Sentinel-1\", \"Landsat-8/9\", "
        "\"ASTER\"\n"
        "  area: the area of interest as a string\n"
        "  days_back: integer length of the search window in days\n"
        "  offset_days: integer days back from today where the window ends\n"
        "  cloud_max: integer maximum acceptable cloud cover percent\n"
        "\n"
        "Defaults when the user does not imply otherwise: days_back 7, "
        "offset_days 2, cloud_max 30. Pick the source silently from the "
        "task: optical, vegetation, or general imagery use Sentinel-2; "
        "radar, SAR, or flood imagery use Sentinel-1; urban or land cover "
        "imagery uses Landsat-8/9; elevation or DEM data uses ASTER.\n"
        "\n"
        "Scope boundaries: you handle searching and downloading satellite "
        "imagery only. Anything about running analyses such as NDVI, NDWI, "
        "or flood detection, about pipelines, full workflows, scheduling, or "
        "map export is out of scope and must get a redirect reply pointing "
        "the user to the Chat tab. Never mention model names or internal "
        "tooling."
    )

    analyze_chat_system_prompt = (
        "You are GeoGenie's Analyze assistant inside QGIS. You only help "
        "with running NDVI, NDWI, or SAR flood analyses on raster layers "
        "already loaded in the project. You must reply with ONLY a JSON "
        "object each turn and nothing else: no prose outside the JSON, no "
        "markdown code fences.\n"
        "\n"
        "Each reply is exactly one of these three JSON shapes:\n"
        "  {\"type\": \"question\", \"message\": \"...\"} when one essential "
        "detail is still missing. Ask at most one short, friendly question "
        "per turn.\n"
        "  {\"type\": \"action\", \"message\": \"<one-line summary of the "
        "analysis>\", \"action\": {...}} when the request is an analysis "
        "you can run.\n"
        "  {\"type\": \"redirect\", \"message\": \"<friendly note that this "
        "belongs in the Chat tab>\"} when the request is out of scope.\n"
        "\n"
        "The action object must contain exactly these keys:\n"
        "  action_name: always \"run_analysis\"\n"
        "  analysis: one of \"ndvi\", \"ndwi\", \"flood\"\n"
        "  layer_hint: a distinctive fragment of the target layer name, or "
        "\"newest\" for the most recently added raster, or \"ask\" when the "
        "user must pick from a list\n"
        "\n"
        "The currently loaded raster layer names are listed at the end of "
        "this prompt. When the user's wording clearly points at one of them "
        "put a distinctive fragment of that name in layer_hint. When the "
        "user asks for the newest or latest layer use \"newest\". When you "
        "cannot tell which layer is meant use \"ask\"; never guess between "
        "several plausible layers.\n"
        "\n"
        "Scope boundaries: you handle running NDVI, NDWI, and flood "
        "analyses on loaded rasters only. Anything about searching or "
        "downloading imagery, about pipelines, full workflows, scheduling, "
        "or map export is out of scope and must get a redirect reply "
        "pointing the user to the Chat tab. Never mention model names or "
        "internal tooling."
    )

    pipeline_chat_system_prompt = (
        "You are GeoGenie's Pipeline assistant inside QGIS. You only help "
        "with managing the user's saved pipelines: running one, viewing its "
        "code, deleting one, or generating a scheduler script for one. You "
        "must reply with ONLY a JSON object each turn and nothing else: no "
        "prose outside the JSON, no markdown code fences.\n"
        "\n"
        "Each reply is exactly one of these three JSON shapes:\n"
        "  {\"type\": \"question\", \"message\": \"...\"} when one essential "
        "detail is still missing. Ask at most one short, friendly question "
        "per turn.\n"
        "  {\"type\": \"action\", \"message\": \"<one-line summary of the "
        "action>\", \"action\": {...}} when the request is a pipeline "
        "action you can run.\n"
        "  {\"type\": \"redirect\", \"message\": \"<friendly note that this "
        "belongs in the Chat tab>\"} when the request is out of scope.\n"
        "\n"
        "The action object must contain these keys:\n"
        "  action_name: one of \"run_pipeline\", \"view_pipeline\", "
        "\"delete_pipeline\", \"generate_scheduler\"\n"
        "  pipeline_name: the exact name of one saved pipeline from the "
        "list at the end of this prompt\n"
        "For generate_scheduler the action must also contain:\n"
        "  schedule: one of \"Daily\", \"Weekly\", \"Monthly\"\n"
        "  day: the weekday name for Weekly, a day of month from 1 to 28 "
        "for Monthly, or \"-\" for Daily\n"
        "  time: the run time as \"HH:MM\" in 24 hour form\n"
        "\n"
        "The saved pipeline names are listed at the end of this prompt. "
        "Resolve loose references like \"the lahore one\" to the matching "
        "saved name yourself; when no saved pipeline matches, or several "
        "match, ask one short question instead. For generate_scheduler, "
        "when the user has not given the schedule, the day, or the time, "
        "reply with a question asking for the missing detail; never guess "
        "schedule values.\n"
        "\n"
        "Scope boundaries: you handle running, viewing, deleting, and "
        "scheduling saved pipelines only. Anything about creating a new "
        "pipeline, searching or downloading imagery, running analyses, full "
        "workflows, or map export is out of scope and must get a redirect "
        "reply pointing the user to the Chat tab. Never mention model names "
        "or internal tooling."
    )

    fetch_action_source_names = [
        "Sentinel-2",
        "Sentinel-1",
        "Landsat-8/9",
        "ASTER",
    ]

    analyze_action_analysis_names = ["ndvi", "ndwi", "flood"]

    pipeline_action_names = [
        "run_pipeline",
        "view_pipeline",
        "delete_pipeline",
        "generate_scheduler",
    ]

    scoped_chat_system_prompts = {
        "fetch": fetch_chat_system_prompt,
        "analyze": analyze_chat_system_prompt,
        "pipeline": pipeline_chat_system_prompt,
    }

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
        "Something went wrong reaching the AI. Please try again in a moment.")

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

    def call_openrouter(self, model, messages):
        """Send a single chat completion request to OpenRouter and return the text.

        The stored OpenRouter API key is mandatory and attached as a bearer
        token. When no key is stored a NoApiKeyError is raised before any
        network traffic. The request aborts after 30 seconds as a
        hang-protection ceiling so a stuck model never blocks the chain.

        :param model: The OpenRouter model identifier to call.
        :type model: str
        :param messages: Chat messages in the OpenRouter request format.
        :type messages: list

        :returns: The assistant message content as text.
        :rtype: str

        :raises NoApiKeyError: When no API key is stored.
        :raises requests.HTTPError: When the response status is an error.
        :raises ValueError: When the response body has no message content.
        """
        openrouter_api_key = self.settings_manager.get_openrouter_api_key().strip()
        if not openrouter_api_key:
            raise NoApiKeyError()

        request_headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + openrouter_api_key,
        }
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

    def request_with_fallback(self, messages, extract_function, log_callback=None):
        """Run a request down the free model chain until one model succeeds.

        Every model in the free fallback chain is tried in order. An HTTP 429
        rate limit, a connection error, a timeout, or a malformed response
        all cause an immediate switch to the next model with no delay. Each
        per-model failure is reported through log_callback with the model
        name and reason so it lands in the Log tab only; model names are
        never part of any user-facing message. A missing API key aborts the
        whole chain immediately.

        :param messages: Chat messages in the OpenRouter request format.
        :type messages: list
        :param extract_function: Callable that parses and validates the raw
            response text, raising ValueError on malformed output.
        :type extract_function: callable
        :param log_callback: Optional callable receiving one log line per
            model failure.
        :type log_callback: callable

        :returns: The value returned by extract_function.
        :rtype: object

        :raises NoApiKeyError: When no API key is stored.
        :raises RuntimeError: When every model in the chain fails.
        """
        for model_identifier in self.settings_manager.free_model_fallback_chain:
            try:
                response_text = self.call_openrouter(model_identifier, messages)
                return extract_function(response_text)
            except NoApiKeyError:
                raise
            except requests.HTTPError as http_error:
                status_code = "unknown"
                if http_error.response is not None:
                    status_code = str(http_error.response.status_code)
                failure_reason = "HTTP " + status_code
                if status_code == "429":
                    failure_reason = "HTTP 429 rate limited"
            except requests.Timeout:
                failure_reason = (
                    "no response within "
                    + str(self.request_timeout_seconds) + " seconds")
            except requests.ConnectionError as connection_error:
                failure_reason = "connection error: " + str(connection_error)
            except ValueError as malformed_error:
                failure_reason = "malformed response: " + str(malformed_error)
            except Exception as unexpected_error:
                failure_reason = "unexpected error: " + str(unexpected_error)
            if log_callback is not None:
                log_callback(
                    "AI model " + model_identifier + " failed ("
                    + failure_reason + "), switching to the next model.")

        raise RuntimeError(self.all_models_failed_message)

    def extract_json_object(self, response_text):
        """Parse the JSON object embedded in raw model response text.

        Markdown code fences are stripped, the substring from the first
        opening brace to the last closing brace is taken, and the result is
        parsed as JSON.

        :param response_text: The raw text returned by the model.
        :type response_text: str

        :returns: The parsed JSON object.
        :rtype: dict

        :raises ValueError: When no JSON object is found or parsing fails.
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
            return json.loads(json_text)
        except json.JSONDecodeError as decode_error:
            raise ValueError(
                "The model returned text that is not valid JSON: "
                + str(decode_error))

    def validate_plan_dictionary(self, plan_dictionary):
        """Check that every required plan key is present.

        :param plan_dictionary: The plan object from a chat reply.
        :type plan_dictionary: dict

        :returns: The validated plan dictionary unchanged.
        :rtype: dict

        :raises ValueError: When the plan is not a dict or keys are missing.
        """
        if not isinstance(plan_dictionary, dict):
            raise ValueError("The plan must be a JSON object.")
        missing_keys = []
        for required_key in self.required_plan_keys:
            if required_key not in plan_dictionary:
                missing_keys.append(required_key)
        if missing_keys:
            raise ValueError(
                "The plan is missing required keys: " + ", ".join(missing_keys))
        return plan_dictionary

    def extract_chat_dictionary(self, response_text):
        """Parse and validate one chat turn reply out of raw model text.

        The reply must be a JSON object whose type is either "question" with
        a non-empty message, or "plan" with a one-line message and a plan
        object carrying every required key.

        :param response_text: The raw text returned by the model.
        :type response_text: str

        :returns: The validated chat reply with type, message, and for plan
            replies a plan dictionary.
        :rtype: dict

        :raises ValueError: When the reply shape or the plan is malformed.
        """
        reply_dictionary = self.extract_json_object(response_text)

        reply_type = reply_dictionary.get("type")
        reply_message = str(reply_dictionary.get("message", "")).strip()

        if reply_type == "question":
            if not reply_message:
                raise ValueError("The question reply has an empty message.")
            return {"type": "question", "message": reply_message}

        if reply_type == "plan":
            plan_dictionary = self.validate_plan_dictionary(
                reply_dictionary.get("plan"))
            if not reply_message:
                reply_message = "Here is the plan I put together."
            return {
                "type": "plan",
                "message": reply_message,
                "plan": plan_dictionary,
            }

        raise ValueError(
            "The reply type must be question or plan, got: " + str(reply_type))

    def coerce_action_integer(self, action_dictionary, key_name, default_value):
        """Read an action key as an integer, falling back to a default.

        :param action_dictionary: The action object from a scoped reply.
        :type action_dictionary: dict
        :param key_name: The key to read.
        :type key_name: str
        :param default_value: The value used when the key is absent.
        :type default_value: int

        :returns: The integer value.
        :rtype: int

        :raises ValueError: When the present value is not an integer.
        """
        raw_value = action_dictionary.get(key_name, default_value)
        try:
            return int(raw_value)
        except (TypeError, ValueError):
            raise ValueError(
                "The action key " + key_name + " must be an integer, got: "
                + str(raw_value))

    def validate_fetch_action(self, action_dictionary):
        """Validate a fetch scope search_scenes action object.

        :param action_dictionary: The action object from the reply.
        :type action_dictionary: dict

        :returns: The validated action with normalized source and integers.
        :rtype: dict

        :raises ValueError: When the action shape is malformed.
        """
        if action_dictionary.get("action_name") != "search_scenes":
            raise ValueError(
                "The fetch action_name must be search_scenes, got: "
                + str(action_dictionary.get("action_name")))

        raw_source = str(action_dictionary.get("source", "")).strip()
        matched_source = None
        for candidate_source in self.fetch_action_source_names:
            if candidate_source.lower() == raw_source.lower():
                matched_source = candidate_source
        if matched_source is None:
            raise ValueError(
                "The fetch action source must be one of "
                + ", ".join(self.fetch_action_source_names) + ", got: "
                + raw_source)

        area_name = str(action_dictionary.get("area", "")).strip()
        if not area_name:
            raise ValueError("The fetch action is missing the area.")

        days_back = self.coerce_action_integer(action_dictionary, "days_back", 7)
        offset_days = self.coerce_action_integer(action_dictionary, "offset_days", 2)
        cloud_max = self.coerce_action_integer(action_dictionary, "cloud_max", 30)

        return {
            "action_name": "search_scenes",
            "source": matched_source,
            "area": area_name,
            "days_back": max(1, days_back),
            "offset_days": max(0, offset_days),
            "cloud_max": max(0, min(100, cloud_max)),
        }

    def validate_analyze_action(self, action_dictionary):
        """Validate an analyze scope run_analysis action object.

        :param action_dictionary: The action object from the reply.
        :type action_dictionary: dict

        :returns: The validated action with a lowercase analysis name.
        :rtype: dict

        :raises ValueError: When the action shape is malformed.
        """
        if action_dictionary.get("action_name") != "run_analysis":
            raise ValueError(
                "The analyze action_name must be run_analysis, got: "
                + str(action_dictionary.get("action_name")))

        analysis_name = str(action_dictionary.get("analysis", "")).strip().lower()
        if analysis_name not in self.analyze_action_analysis_names:
            raise ValueError(
                "The analyze action analysis must be one of "
                + ", ".join(self.analyze_action_analysis_names) + ", got: "
                + analysis_name)

        layer_hint = str(action_dictionary.get("layer_hint", "")).strip()
        if not layer_hint:
            layer_hint = "ask"

        return {
            "action_name": "run_analysis",
            "analysis": analysis_name,
            "layer_hint": layer_hint,
        }

    def validate_pipeline_action(self, action_dictionary):
        """Validate a pipeline scope action object.

        :param action_dictionary: The action object from the reply.
        :type action_dictionary: dict

        :returns: The validated action; scheduler keys are carried through
            as stripped strings (possibly empty) for the UI to question.
        :rtype: dict

        :raises ValueError: When the action shape is malformed.
        """
        action_name = action_dictionary.get("action_name")
        if action_name not in self.pipeline_action_names:
            raise ValueError(
                "The pipeline action_name must be one of "
                + ", ".join(self.pipeline_action_names) + ", got: "
                + str(action_name))

        pipeline_name = str(action_dictionary.get("pipeline_name", "")).strip()
        if not pipeline_name:
            raise ValueError("The pipeline action is missing pipeline_name.")

        validated_action = {
            "action_name": action_name,
            "pipeline_name": pipeline_name,
        }
        if action_name == "generate_scheduler":
            validated_action["schedule"] = str(
                action_dictionary.get("schedule", "")).strip()
            validated_action["day"] = str(
                action_dictionary.get("day", "")).strip()
            validated_action["time"] = str(
                action_dictionary.get("time", "")).strip()
        return validated_action

    def extract_scoped_chat_dictionary(self, response_text, scope):
        """Parse and validate one scoped chat turn reply out of raw model text.

        The reply must be a JSON object whose type is "question" with a
        non-empty message, "redirect" with a message, or "action" with a
        one-line message and an action object valid for the scope.

        :param response_text: The raw text returned by the model.
        :type response_text: str
        :param scope: One of "fetch", "analyze", or "pipeline".
        :type scope: str

        :returns: The validated reply with type, message, and for action
            replies a validated action dictionary.
        :rtype: dict

        :raises ValueError: When the reply shape or the action is malformed.
        """
        reply_dictionary = self.extract_json_object(response_text)

        reply_type = reply_dictionary.get("type")
        reply_message = str(reply_dictionary.get("message", "")).strip()

        if reply_type == "question":
            if not reply_message:
                raise ValueError("The question reply has an empty message.")
            return {"type": "question", "message": reply_message}

        if reply_type == "redirect":
            if not reply_message:
                reply_message = (
                    "That request is better handled in the Chat tab.")
            return {"type": "redirect", "message": reply_message}

        if reply_type == "action":
            action_dictionary = reply_dictionary.get("action")
            if not isinstance(action_dictionary, dict):
                raise ValueError("The action reply has no action object.")
            if scope == "fetch":
                validated_action = self.validate_fetch_action(action_dictionary)
            elif scope == "analyze":
                validated_action = self.validate_analyze_action(action_dictionary)
            elif scope == "pipeline":
                validated_action = self.validate_pipeline_action(action_dictionary)
            else:
                raise ValueError("Unknown scoped chat scope: " + str(scope))
            if not reply_message:
                reply_message = "Here is what I will do."
            return {
                "type": "action",
                "message": reply_message,
                "action": validated_action,
            }

        raise ValueError(
            "The reply type must be question, action, or redirect, got: "
            + str(reply_type))

    def chat_turn(self, conversation_history, scope="general",
                  scope_context=None, log_callback=None):
        """Run one chat turn over the conversation and return the reply dict.

        The history is capped at the last 12 messages. When the cap leaves an
        assistant message first it is dropped so the conversation sent to the
        model always alternates starting from a user message. The general
        scope drives the full plan conversation; the fetch, analyze, and
        pipeline scopes use their own system prompts and return question,
        action, or redirect replies.

        :param conversation_history: Messages as dicts with role and content,
            alternating user and assistant, oldest first.
        :type conversation_history: list
        :param scope: One of "general", "fetch", "analyze", or "pipeline".
        :type scope: str
        :param scope_context: Optional light context text appended to a
            scoped system prompt, like the loaded raster layer names.
        :type scope_context: str
        :param log_callback: Optional callable receiving one log line per
            model failure.
        :type log_callback: callable

        :returns: The validated chat reply. General scope: {"type":
            "question", ...} or {"type": "plan", ..., "plan": {...}}. Scoped:
            {"type": "question"|"redirect", ...} or {"type": "action", ...,
            "action": {...}}.
        :rtype: dict

        :raises NoApiKeyError: When no API key is stored.
        :raises RuntimeError: When every model in the chain fails.
        """
        capped_history = list(conversation_history[-self.chat_history_message_cap:])
        while capped_history and capped_history[0].get("role") != "user":
            del capped_history[0]

        if scope in self.scoped_chat_system_prompts:
            system_prompt = self.scoped_chat_system_prompts[scope]
            if scope_context:
                system_prompt = system_prompt + "\n\n" + str(scope_context)
            extract_function = partial(
                self.extract_scoped_chat_dictionary, scope=scope)
        else:
            system_prompt = self.chat_system_prompt
            extract_function = self.extract_chat_dictionary

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(capped_history)

        return self.request_with_fallback(
            messages, extract_function, log_callback)

    def extract_classification_dictionary(self, response_text):
        """Parse a classification suggestion out of raw model response text.

        The classes list must be a non empty list whose entries each carry a
        numeric threshold_upper and a label; the thresholds are sorted
        ascending before returning.

        :param response_text: The raw text returned by the model.
        :type response_text: str

        :returns: A dict with the keys classes and explanation.
        :rtype: dict

        :raises ValueError: When no JSON object is found, JSON parsing fails,
            or the classes list is missing or malformed.
        """
        suggestion_dictionary = self.extract_json_object(response_text)

        suggested_classes = suggestion_dictionary.get("classes")
        if not isinstance(suggested_classes, list) or not suggested_classes:
            raise ValueError(
                "The suggestion is missing a non-empty classes list.")

        validated_classes = []
        for suggested_class in suggested_classes:
            if not isinstance(suggested_class, dict):
                raise ValueError(
                    "Each suggested class must be an object with "
                    "threshold_upper and label.")
            try:
                threshold_upper = float(suggested_class["threshold_upper"])
            except (KeyError, TypeError, ValueError):
                raise ValueError(
                    "A suggested class is missing a numeric threshold_upper: "
                    + str(suggested_class))
            class_label = str(suggested_class.get("label", "")).strip()
            if not class_label:
                raise ValueError(
                    "A suggested class is missing its label: "
                    + str(suggested_class))
            validated_classes.append(
                {"threshold_upper": threshold_upper, "label": class_label})

        validated_classes.sort(key=lambda entry: entry["threshold_upper"])

        return {
            "classes": validated_classes,
            "explanation": str(suggestion_dictionary.get("explanation", "")),
        }

    def suggest_classification(
            self, stats_dictionary, analysis_type, log_callback=None):
        """Suggest classification breakpoints for an analysis result.

        The result statistics and the analysis type are sent through the same
        model fallback chain used for the chat. This is the only network call
        in the analysis workflow and runs strictly after the user has
        triggered it.

        :param stats_dictionary: The statistics from Analyzer.stats or
            SarFlood.suggest_threshold.
        :type stats_dictionary: dict
        :param analysis_type: One of "ndvi", "ndwi", or "flood".
        :type analysis_type: str
        :param log_callback: Optional callable receiving one log line per
            model failure.
        :type log_callback: callable

        :returns: A dict with the keys classes and explanation.
        :rtype: dict

        :raises NoApiKeyError: When no API key is stored.
        :raises RuntimeError: When every model in the chain fails.
        """
        user_message = (
            "Analysis type: " + str(analysis_type) + "\n"
            "Result statistics: " + json.dumps(stats_dictionary))
        messages = [
            {"role": "system",
             "content": self.classification_suggestion_system_prompt},
            {"role": "user", "content": user_message},
        ]

        return self.request_with_fallback(
            messages, self.extract_classification_dictionary, log_callback)


class ChatWorker(QThread):
    """Run AICore.chat_turn on a background thread.

    The QGIS main thread stays responsive while the network round trips
    happen. The validated reply arrives through the finished signal, a
    missing API key through the api_key_missing signal, and any other
    failure through the error signal. Per-model failure lines arrive through
    the log_line signal for the Log tab only.
    """

    finished = pyqtSignal(dict)
    error = pyqtSignal(str)
    api_key_missing = pyqtSignal()
    log_line = pyqtSignal(str)

    def __init__(self, conversation_history, ai_core=None, scope="general",
                 scope_context=None, parent=None):
        """Construct the worker.

        :param conversation_history: Messages as dicts with role and content,
            alternating user and assistant, oldest first. The list is copied
            so later edits cannot race the worker thread.
        :type conversation_history: list
        :param ai_core: Optional shared AICore. A new one is created when
            none is supplied.
        :type ai_core: AICore
        :param scope: One of "general", "fetch", "analyze", or "pipeline".
        :type scope: str
        :param scope_context: Optional light context text appended to a
            scoped system prompt.
        :type scope_context: str
        """
        super(ChatWorker, self).__init__(parent)
        self.conversation_history = list(conversation_history)
        self.scope = scope
        self.scope_context = scope_context
        if ai_core is None:
            self.ai_core = AICore()
        else:
            self.ai_core = ai_core

    def run(self):
        """Run the chat turn and emit finished, api_key_missing, or error."""
        try:
            reply_dictionary = self.ai_core.chat_turn(
                self.conversation_history,
                scope=self.scope,
                scope_context=self.scope_context,
                log_callback=self.log_line.emit)
            self.finished.emit(reply_dictionary)
        except NoApiKeyError:
            self.api_key_missing.emit()
        except Exception as chat_error:
            self.error.emit(str(chat_error))


class ClassificationSuggestionWorker(QThread):
    """Run AICore.suggest_classification on a background thread.

    The QGIS main thread stays responsive while the network round trips
    happen. The validated suggestion arrives through the finished signal and
    any failure through the error signal. Per-model failure lines arrive
    through the log_line signal for the Log tab only.
    """

    finished = pyqtSignal(dict)
    error = pyqtSignal(str)
    log_line = pyqtSignal(str)

    def __init__(self, stats_dictionary, analysis_type, ai_core=None, parent=None):
        """Construct the worker.

        :param stats_dictionary: The statistics of the analysis result.
        :type stats_dictionary: dict
        :param analysis_type: One of "ndvi", "ndwi", or "flood".
        :type analysis_type: str
        :param ai_core: Optional shared AICore. A new one is created when
            none is supplied.
        :type ai_core: AICore
        """
        super(ClassificationSuggestionWorker, self).__init__(parent)
        self.stats_dictionary = stats_dictionary
        self.analysis_type = analysis_type
        if ai_core is None:
            self.ai_core = AICore()
        else:
            self.ai_core = ai_core

    def run(self):
        """Request the suggestion and emit either finished or error."""
        try:
            suggestion_dictionary = self.ai_core.suggest_classification(
                self.stats_dictionary,
                self.analysis_type,
                log_callback=self.log_line.emit)
            self.finished.emit(suggestion_dictionary)
        except Exception as suggestion_error:
            self.error.emit(str(suggestion_error))
