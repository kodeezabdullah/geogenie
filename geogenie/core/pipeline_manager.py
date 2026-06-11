# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie PipelineManager
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Turns an approved plan dictionary into a reusable standalone PyQGIS pipeline
 script plus a context JSON file, lists and deletes saved pipelines, runs a
 pipeline through subprocess with live output streaming, and generates a
 standalone scheduler script for Windows Task Scheduler or cron. Nothing here
 runs in the background; every action is user triggered. Subprocess runs are
 driven through a QThread worker so the QGIS UI never freezes.
"""

import json
import os
import subprocess
import sys
from datetime import datetime

from qgis.PyQt.QtCore import QThread, pyqtSignal

from .settings_manager import SettingsManager


class PipelineManager:
    """Create, list, delete, run, and schedule GeoGenie pipelines on disk.

    Every pipeline is a pair of files in the configured pipeline save path:
    <name>.py (a standalone PyQGIS script) and <name>.context.json (the full
    plan context with relative internal paths). A third optional file,
    <name>_scheduler.py, is a standalone runner the user registers with
    Windows Task Scheduler or cron themselves.
    """

    context_file_suffix = ".context.json"
    scheduler_file_suffix = "_scheduler.py"

    minimum_free_disk_bytes = 5 * 1024 * 1024 * 1024

    weekday_names = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]

    # cron weekday numbers where 0 is Sunday, indexed to match weekday_names.
    cron_weekday_numbers = [1, 2, 3, 4, 5, 6, 0]

    def __init__(self, settings_manager=None):
        """Construct the pipeline manager.

        :param settings_manager: Optional shared SettingsManager. A new one is
            created when none is supplied.
        :type settings_manager: SettingsManager
        """
        if settings_manager is None:
            self.settings_manager = SettingsManager()
        else:
            self.settings_manager = settings_manager

    def sanitize_pipeline_name(self, raw_pipeline_name):
        """Convert a plan pipeline name into a safe snake_case file name.

        Letters and digits are kept lowercased, every other character becomes
        an underscore, and runs of underscores collapse to one. An empty
        result falls back to "untitled_pipeline".

        :param raw_pipeline_name: The pipeline name from the plan dictionary.
        :type raw_pipeline_name: str

        :returns: A file system safe snake_case pipeline name.
        :rtype: str
        """
        collected_characters = []
        for character in str(raw_pipeline_name).strip().lower():
            if character.isalnum():
                collected_characters.append(character)
            else:
                collected_characters.append("_")
        sanitized_name = "".join(collected_characters)
        while "__" in sanitized_name:
            sanitized_name = sanitized_name.replace("__", "_")
        sanitized_name = sanitized_name.strip("_")
        if not sanitized_name:
            return "untitled_pipeline"
        return sanitized_name

    def resolve_time_intent_days(self, time_intent_value):
        """Resolve a plan time_intent value into a number of days.

        Integers pass through directly. Text descriptions are scanned for a
        leading count and a unit keyword (day, week, month, year). A plain
        "last month" style phrase with no number uses a count of one. When
        nothing can be parsed the default is 30 days.

        :param time_intent_value: The time_intent value from the plan.
        :type time_intent_value: object

        :returns: The window length in whole days.
        :rtype: int
        """
        if isinstance(time_intent_value, int):
            return time_intent_value

        intent_text = str(time_intent_value).lower()

        digit_characters = []
        for character in intent_text:
            if character.isdigit():
                digit_characters.append(character)
            elif digit_characters:
                break
        if digit_characters:
            unit_count = int("".join(digit_characters))
        else:
            unit_count = 1

        if "year" in intent_text:
            return unit_count * 365
        if "month" in intent_text:
            return unit_count * 30
        if "week" in intent_text:
            return unit_count * 7
        if "day" in intent_text:
            return unit_count
        return 30

    def layout_template_path(self, pipeline_name):
        """Return the full .qpt template path for a pipeline name.

        Templates live in a templates/ subfolder under the pipeline save
        path, one per pipeline, named after the sanitized pipeline name.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str

        :returns: The full layout template file path.
        :rtype: str
        """
        return os.path.join(
            self.settings_manager.get_pipeline_save_path(),
            "templates",
            pipeline_name + ".qpt")

    def layout_template_exists(self, pipeline_name):
        """Return whether the layout template for a pipeline is on disk.

        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str

        :returns: True when templates/<pipeline_name>.qpt exists.
        :rtype: bool
        """
        return os.path.exists(self.layout_template_path(pipeline_name))

    def coerce_plan_integer(self, plan_value, default_value):
        """Return a plan value as an integer, falling back to a default.

        :param plan_value: The raw plan value, possibly edited text.
        :type plan_value: object
        :param default_value: The value to use when conversion fails.
        :type default_value: int

        :returns: The integer value.
        :rtype: int
        """
        try:
            return int(plan_value)
        except (TypeError, ValueError):
            return default_value

    def credential_profile_for_source(self, source_name):
        """Return which credential set a plan source needs in generated code.

        :param source_name: The plan source text.
        :type source_name: str

        :returns: "copernicus" for Sentinel sources, "usgs" for Landsat
            sources, or an empty string when no embedded download needs
            credentials (ASTER and unrecognised sources fall back to manual
            archive placement).
        :rtype: str
        """
        lowered_source = str(source_name).lower()
        if "sentinel" in lowered_source:
            return "copernicus"
        if "landsat" in lowered_source:
            return "usgs"
        return ""

    def normalize_osm_layer_names(self, osm_layers_list):
        """Map free text plan OSM layer names onto the supported kinds.

        Roads, buildings, water, and boundary are recognised through keyword
        containment; anything else passes through lowercased so the generated
        script can print a clear unsupported-layer note at run time.

        :param osm_layers_list: The osm_layers values from the plan.
        :type osm_layers_list: list

        :returns: Deduplicated normalised layer names in request order.
        :rtype: list
        """
        normalized_names = []
        for osm_layer_item in osm_layers_list:
            lowered_item = str(osm_layer_item).lower()
            if ("road" in lowered_item or "street" in lowered_item
                    or "highway" in lowered_item):
                normalized_name = "roads"
            elif "building" in lowered_item:
                normalized_name = "buildings"
            elif ("water" in lowered_item or "river" in lowered_item
                    or "lake" in lowered_item):
                normalized_name = "water"
            elif "boundar" in lowered_item or "admin" in lowered_item:
                normalized_name = "boundary"
            else:
                normalized_name = lowered_item.strip()
            if normalized_name and normalized_name not in normalized_names:
                normalized_names.append(normalized_name)
        return normalized_names

    def build_credential_parameter_lines(self, credential_profile):
        """Build the optional embedded credential lines for PARAMETERS.

        For security, no credential values are ever written into the
        generated script. The EMBEDDED_ constants are always emitted empty;
        the recommended path is the GEOGENIE_*_USER and GEOGENIE_*_PASSWORD
        environment variables, which the health check reads first. The
        comment block tells the user they MAY paste credentials into the
        empty constants for convenience, with the plain-text trade-off
        spelled out.

        :param credential_profile: "copernicus", "usgs", or "" for none.
        :type credential_profile: str

        :returns: The PARAMETERS section lines for the embedded credentials.
        :rtype: list
        """
        if credential_profile == "copernicus":
            service_label = "Copernicus Data Space"
            variable_stem = "COPERNICUS"
        elif credential_profile == "usgs":
            service_label = "USGS Earth Explorer"
            variable_stem = "USGS"
        else:
            return []
        return [
            "",
            "# --- CREDENTIALS ---------------------------------------------------",
            "# This pipeline needs your " + service_label + " login.",
            "# RECOMMENDED: set the GEOGENIE_" + variable_stem + "_USER and",
            "# GEOGENIE_" + variable_stem + "_PASSWORD environment variables; the",
            "# health check below reads them first and they keep your secrets out",
            "# of this file.",
            "# OPTIONAL: for convenience you MAY paste your credentials into the",
            "# two constants below instead. If you do, they are stored in this",
            "# file in PLAIN TEXT, so guard the file accordingly and never commit",
            "# it to version control.",
            "EMBEDDED_" + variable_stem + "_USER = \"\"",
            "EMBEDDED_" + variable_stem + "_PASSWORD = \"\"",
        ]

    def build_health_check_section_lines(self, credential_profile, section_rule):
        """Build the HEALTH CHECK section lines for a generated pipeline.

        The section verifies the credentials the embedded download needs
        (environment variables first, embedded constants as the fallback),
        that BASE_DIR exists and OUTPUT_DIR can be created, that at least
        5 GB of disk is free on the output drive, and that the internet is
        reachable through a socket to 8.8.8.8:53. Any failure prints a clear
        message and exits with status 1 before any download begins.

        :param credential_profile: "copernicus", "usgs", or "" for none.
        :type credential_profile: str
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the HEALTH CHECK section.
        :rtype: list
        """
        section_lines = [
            section_rule,
            "# HEALTH CHECK",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 5 Health check\")",
            "health_failures = []",
            "",
        ]
        if credential_profile == "copernicus":
            section_lines.extend([
                "copernicus_user = os.environ.get(\"GEOGENIE_COPERNICUS_USER\", \"\")",
                "copernicus_password = os.environ.get(",
                "    \"GEOGENIE_COPERNICUS_PASSWORD\", \"\")",
                "if copernicus_user == \"\":",
                "    copernicus_user = EMBEDDED_COPERNICUS_USER",
                "if copernicus_password == \"\":",
                "    copernicus_password = EMBEDDED_COPERNICUS_PASSWORD",
                "if copernicus_user == \"\" or copernicus_password == \"\":",
                "    health_failures.append(",
                "        \"Copernicus credentials are missing. Recommended: set the\"",
                "        \" GEOGENIE_COPERNICUS_USER and GEOGENIE_COPERNICUS_PASSWORD\"",
                "        \" environment variables. Alternative: paste them into the\"",
                "        \" EMBEDDED_COPERNICUS_USER and EMBEDDED_COPERNICUS_PASSWORD\"",
                "        \" constants in the PARAMETERS section. Then rerun this\"",
                "        \" pipeline.\")",
                "",
            ])
        elif credential_profile == "usgs":
            section_lines.extend([
                "usgs_user = os.environ.get(\"GEOGENIE_USGS_USER\", \"\")",
                "usgs_password = os.environ.get(\"GEOGENIE_USGS_PASSWORD\", \"\")",
                "if usgs_user == \"\":",
                "    usgs_user = EMBEDDED_USGS_USER",
                "if usgs_password == \"\":",
                "    usgs_password = EMBEDDED_USGS_PASSWORD",
                "if usgs_user == \"\" or usgs_password == \"\":",
                "    health_failures.append(",
                "        \"USGS credentials are missing. Recommended: set the\"",
                "        \" GEOGENIE_USGS_USER and GEOGENIE_USGS_PASSWORD environment\"",
                "        \" variables. Alternative: paste them into the\"",
                "        \" EMBEDDED_USGS_USER and EMBEDDED_USGS_PASSWORD constants in\"",
                "        \" the PARAMETERS section. Then rerun this pipeline.\")",
                "",
            ])
        section_lines.extend([
            "if not os.path.isdir(BASE_DIR):",
            "    health_failures.append(\"BASE_DIR does not exist: \" + BASE_DIR)",
            "try:",
            "    os.makedirs(OUTPUT_DIR, exist_ok=True)",
            "except OSError as output_dir_error:",
            "    health_failures.append(",
            "        \"OUTPUT_DIR could not be created: \" + str(output_dir_error))",
            "",
            "if os.path.isdir(OUTPUT_DIR):",
            "    free_disk_bytes = shutil.disk_usage(OUTPUT_DIR).free",
            "    if free_disk_bytes < 5 * 1024 * 1024 * 1024:",
            "        health_failures.append(",
            "            \"Less than 5 GB free on the output drive: \"",
            "            + str(free_disk_bytes) + \" bytes available.\")",
            "",
            "connection_test_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)",
            "connection_test_socket.settimeout(5)",
            "try:",
            "    connection_test_socket.connect((\"8.8.8.8\", 53))",
            "except OSError:",
            "    health_failures.append(",
            "        \"No internet connection: could not reach 8.8.8.8 on port 53.\")",
            "finally:",
            "    connection_test_socket.close()",
            "",
            "if health_failures:",
            "    for failure_message in health_failures:",
            "        print(\"HEALTH CHECK FAILED: \" + failure_message)",
            "    sys.exit(1)",
            "print(\"Health check passed.\")",
            "",
        ])
        return section_lines

    def build_geocode_lines(self):
        """Build the Nominatim geocoding lines used inside download blocks.

        The lines are indented one level for use inside the
        "if no product was reused" branch of the DOWNLOAD section. A proper
        User-Agent is sent per the Nominatim usage policy and the resulting
        bounding box lands in min/max longitude/latitude variables.

        :returns: The indented geocoding script lines.
        :rtype: list
        """
        return [
            "    geocode_headers = {",
            "        \"User-Agent\": \"GeoGenie-Pipeline/1.0 (geospatial automation)\"}",
            "    try:",
            "        geocode_response = requests.get(",
            "            \"https://nominatim.openstreetmap.org/search\",",
            "            headers=geocode_headers,",
            "            params={\"q\": AREA, \"format\": \"json\", \"limit\": 1},",
            "            timeout=30)",
            "        geocode_response.raise_for_status()",
            "    except requests.RequestException as geocode_error:",
            "        print(\"Could not reach the OpenStreetMap geocoder: \"",
            "              + str(geocode_error))",
            "        sys.exit(1)",
            "    geocode_results = geocode_response.json()",
            "    if not geocode_results:",
            "        print(\"No location matched AREA: \" + AREA)",
            "        sys.exit(1)",
            "    # Nominatim boundingbox is [south, north, west, east] as strings.",
            "    south_latitude, north_latitude, west_longitude, east_longitude = (",
            "        geocode_results[0][\"boundingbox\"])",
            "    min_longitude = float(west_longitude)",
            "    min_latitude = float(south_latitude)",
            "    max_longitude = float(east_longitude)",
            "    max_latitude = float(north_latitude)",
            "    print(\"Area bounding box: \" + str(",
            "        (min_longitude, min_latitude, max_longitude, max_latitude)))",
        ]

    def build_download_section_lines(self, source_name, section_rule):
        """Build the DOWNLOAD section lines for a generated pipeline script.

        Sentinel-1 and Sentinel-2 plans embed a self-contained Copernicus
        Data Space flow: Nominatim geocoding, STAC search with the cloud
        filter (Sentinel-2 only), lowest-cloud scene selection, a Keycloak
        bearer token, and a chunked OData download whose progress markers
        step from 10 to 60 by percent. Landsat plans embed the landsatxplore
        path behind an import guard carrying the exact pip command. A product
        archive already in OUTPUT_DIR whose acquisition date falls inside the
        search window is reused so re-runs are idempotent. Other sources get
        a printed manual-placement note.

        :param source_name: The plan source text.
        :type source_name: str
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the DOWNLOAD section.
        :rtype: list
        """
        lowered_source = str(source_name).lower()
        compact_source = lowered_source.replace("-", "").replace(" ", "")

        section_lines = [
            section_rule,
            "# DOWNLOAD",
            section_rule,
            "# Download progress occupies the 10 to 60 percent range.",
            "print(\"GEOGENIE_PROGRESS 10 Downloading scenes\")",
        ]

        if "sentinel" in lowered_source:
            if "sentinel1" in compact_source:
                collection_name = "SENTINEL-1"
                product_prefix = "S1"
            else:
                collection_name = "SENTINEL-2"
                product_prefix = "S2"
            section_lines.extend([
                "",
                "# Idempotent re-runs: a product zip already in OUTPUT_DIR whose",
                "# acquisition date falls inside the search window is reused.",
                "product_zip_path = \"\"",
                "for existing_file_name in sorted(os.listdir(OUTPUT_DIR)):",
                "    if not existing_file_name.lower().endswith(\".zip\"):",
                "        continue",
                "    if not existing_file_name.upper().startswith(\""
                + product_prefix + "\"):",
                "        continue",
                "    existing_stamp_match = re.search(",
                "        r\"(\\d{8})T\\d{6}\", existing_file_name)",
                "    if existing_stamp_match is None:",
                "        continue",
                "    existing_date = datetime.strptime(",
                "        existing_stamp_match.group(1), \"%Y%m%d\")",
                "    if start_date <= existing_date <= end_date:",
                "        product_zip_path = os.path.join(OUTPUT_DIR, existing_file_name)",
                "        print(\"Reusing existing product zip: \" + existing_file_name)",
                "        break",
                "",
                "if product_zip_path == \"\":",
            ])
            section_lines.extend(self.build_geocode_lines())
            section_lines.extend([
                "",
                "    search_body = {",
                "        \"collections\": [\"" + collection_name + "\"],",
                "        \"intersects\": {",
                "            \"type\": \"Polygon\",",
                "            \"coordinates\": [[",
                "                [min_longitude, min_latitude],",
                "                [max_longitude, min_latitude],",
                "                [max_longitude, max_latitude],",
                "                [min_longitude, max_latitude],",
                "                [min_longitude, min_latitude],",
                "            ]],",
                "        },",
                "        \"datetime\": start_date.strftime(\"%Y-%m-%d\") + \"T00:00:00Z/\"",
                "        + end_date.strftime(\"%Y-%m-%d\") + \"T23:59:59Z\",",
                "        \"limit\": 50,",
                "    }",
            ])
            if collection_name == "SENTINEL-2":
                section_lines.append(
                    "    search_body[\"query\"] = {\"eo:cloud_cover\":"
                    " {\"lte\": CLOUD_MAX}}")
            section_lines.extend([
                "    try:",
                "        stac_response = requests.post(",
                "            \"https://catalogue.dataspace.copernicus.eu/stac/search\",",
                "            json=search_body, timeout=60)",
                "        stac_response.raise_for_status()",
                "    except requests.RequestException as search_error:",
                "        print(\"Copernicus scene search failed: \" + str(search_error))",
                "        sys.exit(1)",
                "    stac_features = stac_response.json().get(\"features\", [])",
                "    if not stac_features:",
                "        print(\"No scenes found for AREA in the search window. Widen\"",
                "              \" TIME_INTENT or raise CLOUD_MAX and rerun.\")",
                "        sys.exit(1)",
                "",
                "    # The lowest cloud cover scene wins; Sentinel-1 is radar and",
                "    # carries no cloud property, so its first scene is taken.",
                "    best_feature = stac_features[0]",
                "    best_cloud = best_feature.get(\"properties\", {}).get(\"eo:cloud_cover\")",
                "    for stac_feature in stac_features[1:]:",
                "        feature_cloud = stac_feature.get(",
                "            \"properties\", {}).get(\"eo:cloud_cover\")",
                "        if feature_cloud is None:",
                "            continue",
                "        if best_cloud is None or feature_cloud < best_cloud:",
                "            best_feature = stac_feature",
                "            best_cloud = feature_cloud",
                "    product_id = best_feature.get(\"id\", \"\")",
                "    print(\"Selected scene: \" + product_id",
                "          + \" (cloud cover \" + str(best_cloud) + \")\")",
                "",
                "    token_body = {",
                "        \"client_id\": \"cdse-public\",",
                "        \"grant_type\": \"password\",",
                "        \"username\": copernicus_user,",
                "        \"password\": copernicus_password,",
                "    }",
                "    try:",
                "        token_response = requests.post(",
                "            \"https://identity.dataspace.copernicus.eu/auth/realms/CDSE\"",
                "            \"/protocol/openid-connect/token\",",
                "            data=token_body, timeout=30)",
                "        if token_response.status_code == 401:",
                "            print(\"Copernicus authentication failed. Check the\"",
                "                  \" credentials this pipeline is using.\")",
                "            sys.exit(1)",
                "        token_response.raise_for_status()",
                "    except requests.RequestException as token_error:",
                "        print(\"Copernicus token request failed: \" + str(token_error))",
                "        sys.exit(1)",
                "    access_token = token_response.json().get(\"access_token\", \"\")",
                "    if access_token == \"\":",
                "        print(\"Copernicus identity service returned no access token.\")",
                "        sys.exit(1)",
                "",
                "    download_url = (\"https://catalogue.dataspace.copernicus.eu/odata/v1\"",
                "                    \"/Products(\" + product_id + \")/$value\")",
                "    product_zip_path = os.path.join(OUTPUT_DIR, product_id + \".zip\")",
                "    try:",
                "        download_response = requests.get(",
                "            download_url,",
                "            headers={\"Authorization\": \"Bearer \" + access_token},",
                "            stream=True, timeout=60)",
                "        download_response.raise_for_status()",
                "    except requests.RequestException as download_error:",
                "        print(\"Scene download failed: \" + str(download_error))",
                "        sys.exit(1)",
                "    total_bytes = int(download_response.headers.get(\"Content-Length\", 0))",
                "    downloaded_bytes = 0",
                "    last_progress_marker = 10",
                "    with open(product_zip_path, \"wb\") as product_file:",
                "        for data_chunk in download_response.iter_content(1024 * 1024):",
                "            if not data_chunk:",
                "                continue",
                "            product_file.write(data_chunk)",
                "            downloaded_bytes = downloaded_bytes + len(data_chunk)",
                "            if total_bytes > 0:",
                "                progress_marker = min(",
                "                    60, 10 + int(downloaded_bytes * 50 / total_bytes))",
                "                if progress_marker > last_progress_marker:",
                "                    last_progress_marker = progress_marker",
                "                    print(\"GEOGENIE_PROGRESS \" + str(progress_marker)",
                "                          + \" Downloading scenes\", flush=True)",
                "    print(\"Downloaded product: \" + product_zip_path)",
                "",
                "print(\"GEOGENIE_PROGRESS 60 Download complete\")",
                "",
            ])
            return section_lines

        if "landsat" in lowered_source:
            section_lines.extend([
                "",
                "# Idempotent re-runs: a Landsat product archive already in",
                "# OUTPUT_DIR whose acquisition date falls inside the search",
                "# window is reused.",
                "product_archive_path = \"\"",
                "for existing_file_name in sorted(os.listdir(OUTPUT_DIR)):",
                "    lower_existing_name = existing_file_name.lower()",
                "    if not lower_existing_name.endswith(",
                "            (\".tar\", \".tar.gz\", \".tgz\", \".zip\")):",
                "        continue",
                "    if not existing_file_name.upper().startswith((\"LC08\", \"LC09\")):",
                "        continue",
                "    existing_stamp_match = re.search(r\"_(\\d{8})_\", existing_file_name)",
                "    if existing_stamp_match is None:",
                "        continue",
                "    existing_date = datetime.strptime(",
                "        existing_stamp_match.group(1), \"%Y%m%d\")",
                "    if start_date <= existing_date <= end_date:",
                "        product_archive_path = os.path.join(",
                "            OUTPUT_DIR, existing_file_name)",
                "        print(\"Reusing existing product archive: \"",
                "              + existing_file_name)",
                "        break",
                "",
                "if product_archive_path == \"\":",
                "    try:",
                "        from landsatxplore.api import API",
                "        from landsatxplore.earthexplorer import EarthExplorer",
                "    except ImportError:",
                "        print(\"The landsatxplore library is required for Landsat\"",
                "              \" downloads but is not installed. Install it with:\"",
                "              \" python -m pip install landsatxplore\")",
                "        sys.exit(1)",
            ])
            section_lines.extend(self.build_geocode_lines())
            section_lines.extend([
                "",
                "    try:",
                "        landsat_api = API(usgs_user, usgs_password)",
                "    except Exception as login_error:",
                "        print(\"USGS authentication failed: \" + str(login_error))",
                "        sys.exit(1)",
                "    try:",
                "        search_results = landsat_api.search(",
                "            dataset=\"landsat_ot_c2_l2\",",
                "            bbox=(min_longitude, min_latitude,",
                "                  max_longitude, max_latitude),",
                "            start_date=start_date.strftime(\"%Y-%m-%d\"),",
                "            end_date=end_date.strftime(\"%Y-%m-%d\"),",
                "            max_cloud_cover=CLOUD_MAX)",
                "    finally:",
                "        landsat_api.logout()",
                "    if not search_results:",
                "        print(\"No Landsat scenes found for AREA in the search\"",
                "              \" window. Widen TIME_INTENT or raise CLOUD_MAX and\"",
                "              \" rerun.\")",
                "        sys.exit(1)",
                "    best_result = search_results[0]",
                "    best_cloud = best_result.get(\"cloud_cover\")",
                "    for search_result in search_results[1:]:",
                "        result_cloud = search_result.get(\"cloud_cover\")",
                "        if result_cloud is None:",
                "            continue",
                "        if best_cloud is None or result_cloud < best_cloud:",
                "            best_result = search_result",
                "            best_cloud = result_cloud",
                "    print(\"Selected scene: \"",
                "          + str(best_result.get(\"display_id\",",
                "                                best_result.get(\"entity_id\")))",
                "          + \" (cloud cover \" + str(best_cloud) + \")\")",
                "    print(\"GEOGENIE_PROGRESS 30 Downloading scenes\")",
                "    earth_explorer = EarthExplorer(usgs_user, usgs_password)",
                "    try:",
                "        product_archive_path = earth_explorer.download(",
                "            best_result.get(\"entity_id\", \"\"), output_dir=OUTPUT_DIR)",
                "    finally:",
                "        earth_explorer.logout()",
                "    print(\"Downloaded product: \" + str(product_archive_path))",
                "",
                "print(\"GEOGENIE_PROGRESS 60 Download complete\")",
                "",
            ])
            return section_lines

        section_lines.extend([
            "# Automatic download is not embedded for source: "
            + str(source_name) + ".",
            "# Place the product archive (zip or tar) in OUTPUT_DIR manually and",
            "# rerun; the later sections pick it up from there.",
            "print(\"Automatic download is not embedded for this source;\"",
            "      \" using whatever product archives are already in OUTPUT_DIR.\")",
            "print(\"GEOGENIE_PROGRESS 60 Download complete\")",
            "",
        ])
        return section_lines

    def build_load_layers_section_lines(
            self, wants_optical_index, wants_flood, section_rule):
        """Build the LOAD LAYERS section lines for a generated pipeline.

        Every product archive sitting in OUTPUT_DIR is extracted into a
        sibling folder named after its stem, skipping folders that already
        hold content (mirroring Analyzer.extract_product). Optical plans then
        locate the Sentinel-2 JP2 bands (L1C IMG_DATA or L2A resolution
        folders, finest resolution wins) or Landsat Collection 2 Level 2
        SR_B*.TIF bands into a band_paths dict consumed by the CLIP and
        ANALYSIS sections. Flood plans locate the newest Sentinel-1 GRD
        measurement GeoTIFF, preferring VV polarisation.

        :param wants_optical_index: Whether the plan asks for NDVI or NDWI.
        :type wants_optical_index: bool
        :param wants_flood: Whether the plan asks for flood analysis.
        :type wants_flood: bool
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the LOAD LAYERS section.
        :rtype: list
        """
        section_lines = [
            section_rule,
            "# LOAD LAYERS",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 65 Loading layers\")",
            "# Every product archive in OUTPUT_DIR that has not been extracted",
            "# yet is unpacked into a sibling folder named after the archive stem.",
            "archive_suffixes = (\".zip\", \".tar\", \".tar.gz\", \".tgz\")",
            "for product_file_name in sorted(os.listdir(OUTPUT_DIR)):",
            "    lower_product_name = product_file_name.lower()",
            "    product_stem = \"\"",
            "    for archive_suffix in archive_suffixes:",
            "        if lower_product_name.endswith(archive_suffix):",
            "            product_stem = product_file_name[",
            "                :len(product_file_name) - len(archive_suffix)]",
            "            break",
            "    if product_stem == \"\":",
            "        continue",
            "    extract_directory = os.path.join(OUTPUT_DIR, product_stem)",
            "    if (os.path.isdir(extract_directory)",
            "            and len(os.listdir(extract_directory)) > 0):",
            "        continue",
            "    print(\"Extracting product: \" + product_file_name)",
            "    archive_path = os.path.join(OUTPUT_DIR, product_file_name)",
            "    if lower_product_name.endswith(\".zip\"):",
            "        with zipfile.ZipFile(archive_path, \"r\") as archive_handle:",
            "            geogenie_safe_extract_zip(archive_handle, extract_directory)",
            "    else:",
            "        with tarfile.open(archive_path, \"r:*\") as archive_handle:",
            "            geogenie_safe_extract_tar(archive_handle, extract_directory)",
        ]
        if wants_optical_index:
            section_lines.extend([
                "",
                "# Locate the analysis bands: Sentinel-2 JP2 files in IMG_DATA",
                "# (L1C) or R10m/R20m/R60m (L2A, finest resolution wins) folders,",
                "# and Landsat Collection 2 Level 2 SR_B*.TIF reflectance bands.",
                "sentinel_band_pattern = re.compile(",
                "    r\"_(B0[348])(?:_([0-9]+)m)?\\.jp2$\", re.IGNORECASE)",
                "landsat_band_pattern = re.compile(",
                "    r\"_(SR_B[345])\\.TIF$\", re.IGNORECASE)",
                "sentinel_band_resolutions = {}",
                "band_paths = {}",
                "for walk_root, walk_directories, walk_file_names in os.walk(OUTPUT_DIR):",
                "    normalized_root = walk_root.replace(\"\\\\\", \"/\").lower()",
                "    for walk_file_name in walk_file_names:",
                "        full_file_path = os.path.join(walk_root, walk_file_name)",
                "        sentinel_match = sentinel_band_pattern.search(walk_file_name)",
                "        if sentinel_match is not None and \"/img_data\" in normalized_root:",
                "            band_name = sentinel_match.group(1).upper()",
                "            if sentinel_match.group(2) is None:",
                "                band_resolution = 10",
                "            else:",
                "                band_resolution = int(sentinel_match.group(2))",
                "            known_resolution = sentinel_band_resolutions.get(band_name)",
                "            if known_resolution is None or band_resolution < known_resolution:",
                "                sentinel_band_resolutions[band_name] = band_resolution",
                "                band_paths[band_name] = full_file_path",
                "            continue",
                "        landsat_match = landsat_band_pattern.search(walk_file_name)",
                "        if landsat_match is not None:",
                "            band_name = landsat_match.group(1).upper()",
                "            if band_name not in band_paths:",
                "                band_paths[band_name] = full_file_path",
                "if band_paths:",
                "    print(\"Located bands: \" + \", \".join(sorted(band_paths)))",
                "else:",
                "    print(\"No analysis bands were located under \" + OUTPUT_DIR + \".\")",
            ])
        if wants_flood:
            section_lines.extend([
                "",
                "# Locate the newest Sentinel-1 GRD measurement GeoTIFF (the",
                "# after scene), preferring the VV polarisation.",
                "measurement_candidates = []",
                "for walk_root, walk_directories, walk_file_names in os.walk(OUTPUT_DIR):",
                "    normalized_root = walk_root.replace(\"\\\\\", \"/\").lower()",
                "    if not normalized_root.endswith(\"/measurement\"):",
                "        continue",
                "    for walk_file_name in walk_file_names:",
                "        if walk_file_name.lower().endswith((\".tif\", \".tiff\")):",
                "            measurement_candidates.append(",
                "                os.path.join(walk_root, walk_file_name))",
                "measurement_path = \"\"",
                "for candidate_path in sorted(measurement_candidates, reverse=True):",
                "    if \"-vv-\" in os.path.basename(candidate_path).lower():",
                "        measurement_path = candidate_path",
                "        break",
                "if measurement_path == \"\" and measurement_candidates:",
                "    measurement_path = sorted(measurement_candidates, reverse=True)[0]",
                "if measurement_path == \"\":",
                "    print(\"No GRD measurement GeoTIFF was located under \"",
                "          + OUTPUT_DIR + \".\")",
                "else:",
                "    print(\"Selected measurement: \"",
                "          + os.path.basename(measurement_path))",
            ])
        section_lines.append("")
        return section_lines

    def build_fetch_osm_section_lines(self, normalized_osm_layers, section_rule):
        """Build the FETCH OSM section lines for a generated pipeline.

        When the plan requests OSM layers the section fetches each one
        through a guarded osmnx import (buildings, roads, water, boundary,
        matching the OsmPuller tags) and writes GeoPackages into OUTPUT_DIR
        named <area_token>_<layer>.gpkg, reusing files that already exist.
        A missing osmnx prints the pip command and skips cleanly; per-layer
        failures are caught so one bad layer never kills the run.

        :param normalized_osm_layers: Layer names from normalize_osm_layer_names.
        :type normalized_osm_layers: list
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the FETCH OSM section.
        :rtype: list
        """
        section_lines = [
            section_rule,
            "# FETCH OSM",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 70 Fetching OSM layers\")",
        ]
        if not normalized_osm_layers:
            section_lines.extend([
                "# The plan requested no OSM layers.",
                "print(\"No OSM layers requested.\")",
                "",
            ])
            return section_lines
        section_lines.extend([
            "area_token = \"\".join(",
            "    character if character.isalnum() else \"_\"",
            "    for character in AREA).strip(\"_\").lower()",
            "if area_token == \"\":",
            "    area_token = \"area\"",
            "try:",
            "    import osmnx",
            "    osmnx_available = True",
            "except ImportError:",
            "    osmnx_available = False",
            "    print(\"osmnx is not installed; skipping OSM layers. Install it\"",
            "          \" with: python -m pip install osmnx\")",
            "if osmnx_available:",
            "    requested_osm_layers = " + repr(list(normalized_osm_layers)),
            "    for osm_layer_name in requested_osm_layers:",
            "        osm_output_path = os.path.join(",
            "            OUTPUT_DIR, area_token + \"_\" + osm_layer_name + \".gpkg\")",
            "        if os.path.exists(osm_output_path):",
            "            print(\"Reusing existing OSM layer: \" + osm_output_path)",
            "            continue",
            "        try:",
            "            if osm_layer_name == \"buildings\":",
            "                osm_features = osmnx.features_from_place(",
            "                    AREA, {\"building\": True})",
            "            elif osm_layer_name == \"roads\":",
            "                road_graph = osmnx.graph_from_place(",
            "                    AREA, network_type=\"drive\")",
            "                road_nodes, osm_features = osmnx.graph_to_gdfs(road_graph)",
            "            elif osm_layer_name == \"water\":",
            "                osm_features = osmnx.features_from_place(",
            "                    AREA, {\"natural\": [\"water\"], \"water\": True,",
            "                           \"waterway\": True})",
            "            elif osm_layer_name == \"boundary\":",
            "                osm_features = osmnx.geocode_to_gdf(AREA)",
            "            else:",
            "                print(\"OSM layer not supported in generated\"",
            "                      \" pipelines: \" + osm_layer_name)",
            "                continue",
            "            if osm_features is None or len(osm_features) == 0:",
            "                print(\"OpenStreetMap returned no \" + osm_layer_name",
            "                      + \" features for \" + AREA + \".\")",
            "                continue",
            "            osm_features.to_file(",
            "                osm_output_path, layer=osm_layer_name, driver=\"GPKG\")",
            "            print(\"Saved OSM \" + osm_layer_name + \": \" + osm_output_path)",
            "        except Exception as osm_error:",
            "            print(\"OSM fetch failed for \" + osm_layer_name + \": \"",
            "                  + str(osm_error))",
            "",
        ])
        return section_lines

    def build_clip_section_lines(
            self, normalized_osm_layers, wants_optical_index, section_rule):
        """Build the CLIP section lines for a generated pipeline script.

        When an OSM boundary layer was requested and the plan has optical
        analysis bands, each located band is clipped to the boundary
        GeoPackage through a gdal.Warp cutline (cropToCutline) into
        OUTPUT_DIR and band_paths is repointed at the clipped GeoTIFFs so
        the ANALYSIS section computes on the clipped extent. Without a
        boundary or without optical bands the section prints a skip note.

        :param normalized_osm_layers: Layer names from normalize_osm_layer_names.
        :type normalized_osm_layers: list
        :param wants_optical_index: Whether the plan asks for NDVI or NDWI.
        :type wants_optical_index: bool
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the CLIP section.
        :rtype: list
        """
        section_lines = [
            section_rule,
            "# CLIP",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 75 Clipping rasters\")",
        ]
        if "boundary" not in normalized_osm_layers:
            section_lines.extend([
                "# No OSM boundary was requested, so the rasters stay unclipped.",
                "print(\"No boundary layer requested; skipping clip.\")",
                "",
            ])
            return section_lines
        if not wants_optical_index:
            section_lines.extend([
                "# Clipping applies to the optical analysis bands; this plan has",
                "# no NDVI or NDWI step, so nothing is clipped.",
                "print(\"No optical analysis bands to clip.\")",
                "",
            ])
            return section_lines
        section_lines.extend([
            "from osgeo import gdal",
            "",
            "boundary_geopackage_path = os.path.join(",
            "    OUTPUT_DIR, area_token + \"_boundary.gpkg\")",
            "if not os.path.exists(boundary_geopackage_path):",
            "    print(\"Boundary GeoPackage not found: \" + boundary_geopackage_path",
            "          + \"; the rasters stay unclipped.\")",
            "elif not band_paths:",
            "    print(\"No bands were located, so there is nothing to clip.\")",
            "else:",
            "    for band_name in sorted(band_paths):",
            "        clipped_band_path = os.path.join(",
            "            OUTPUT_DIR, \"clipped_\" + band_name.lower() + \".tif\")",
            "        clipped_dataset = gdal.Warp(",
            "            clipped_band_path, band_paths[band_name], format=\"GTiff\",",
            "            cutlineDSName=boundary_geopackage_path, cropToCutline=True,",
            "            dstNodata=0,",
            "            creationOptions=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
            "        if clipped_dataset is None:",
            "            print(\"Clip failed for band \" + band_name",
            "                  + \"; the unclipped band is used instead.\")",
            "            continue",
            "        clipped_dataset = None",
            "        band_paths[band_name] = clipped_band_path",
            "        print(\"Clipped band \" + band_name + \" to the boundary.\")",
            "",
        ])
        return section_lines

    def build_analysis_section_lines(self, analysis_list, section_rule):
        """Build the ANALYSIS section lines for a generated pipeline script.

        NDVI and NDWI requests embed a real gdal plus numpy normalised
        difference implementation reading the band_paths dict prepared by
        the LOAD LAYERS section (and possibly repointed at clipped bands by
        the CLIP section), guarding division and writing Float32 GeoTIFFs
        with -9999 nodata. Flood requests embed the standalone SNAP-free
        Sentinel-1 GRD flow mirrored from the SarFlood module: geocode the
        measurement through its embedded GCPs with gdal.Warp, convert to
        decibels, align the after scene onto the before grid, and write a
        binary flood mask; the before scene comes from the BEFORE_IMAGE_PATH
        parameter the user fills in. Any other requested analyses print a
        clear note.

        :param analysis_list: The analysis names from the plan dictionary.
        :type analysis_list: list
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the ANALYSIS section.
        :rtype: list
        """
        analysis_names = [str(analysis_item) for analysis_item in analysis_list]
        lowered_names = [analysis_name.lower() for analysis_name in analysis_names]
        wants_ndvi = any("ndvi" in lowered_name for lowered_name in lowered_names)
        wants_ndwi = any("ndwi" in lowered_name for lowered_name in lowered_names)
        wants_flood = any("flood" in lowered_name for lowered_name in lowered_names)

        section_lines = [
            section_rule,
            "# ANALYSIS",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 85 Running analysis\")",
        ]

        if not wants_ndvi and not wants_ndwi and not wants_flood:
            section_lines.extend([
                "# Requested analyses: "
                + (", ".join(analysis_names) or "none requested") + ".",
                "print(\"No embedded analysis step for this plan.\")",
                "",
            ])
            return section_lines

        section_lines.extend([
            "import numpy",
            "from osgeo import gdal",
            "",
        ])

        if wants_ndvi or wants_ndwi:
            section_lines.append("requested_indices = []")
            if wants_ndvi:
                section_lines.append(
                    "requested_indices.append((\"ndvi\", [\"B08\", \"SR_B5\"],"
                    " [\"B04\", \"SR_B4\"]))")
            if wants_ndwi:
                section_lines.append(
                    "requested_indices.append((\"ndwi\", [\"B03\", \"SR_B3\"],"
                    " [\"B08\", \"SR_B5\"]))")
            section_lines.extend([
                "",
                "for index_name, first_band_options, second_band_options in requested_indices:",
                "    first_band_path = \"\"",
                "    for band_option in first_band_options:",
                "        if band_option in band_paths:",
                "            first_band_path = band_paths[band_option]",
                "            break",
                "    second_band_path = \"\"",
                "    for band_option in second_band_options:",
                "        if band_option in band_paths:",
                "            second_band_path = band_paths[band_option]",
                "            break",
                "    if first_band_path == \"\" or second_band_path == \"\":",
                "        print(\"Skipping \" + index_name + \": required bands not found under \"",
                "              + OUTPUT_DIR + \". Download and extract a product first.\")",
                "        continue",
                "    first_dataset = gdal.Open(first_band_path)",
                "    second_dataset = gdal.Open(second_band_path)",
                "    if first_dataset is None or second_dataset is None:",
                "        print(\"Skipping \" + index_name + \": GDAL could not open the bands.\")",
                "        continue",
                "    first_array = first_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)",
                "    second_array = second_dataset.GetRasterBand(1).ReadAsArray().astype(numpy.float32)",
                "    if first_array.shape != second_array.shape:",
                "        print(\"Skipping \" + index_name + \": the band sizes differ.\")",
                "        continue",
                "    with numpy.errstate(divide=\"ignore\", invalid=\"ignore\"):",
                "        index_array = (first_array - second_array) / (first_array + second_array)",
                "    index_array[numpy.logical_not(numpy.isfinite(index_array))] = -9999.0",
                "    index_output_path = os.path.join(",
                "        OUTPUT_DIR, index_name + \"_\" + end_date.strftime(\"%Y%m%d\") + \".tif\")",
                "    geotiff_driver = gdal.GetDriverByName(\"GTiff\")",
                "    index_dataset = geotiff_driver.Create(",
                "        index_output_path, first_dataset.RasterXSize, first_dataset.RasterYSize,",
                "        1, gdal.GDT_Float32, options=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
                "    index_dataset.SetGeoTransform(first_dataset.GetGeoTransform())",
                "    index_dataset.SetProjection(first_dataset.GetProjection())",
                "    index_band = index_dataset.GetRasterBand(1)",
                "    index_band.SetNoDataValue(-9999.0)",
                "    index_band.WriteArray(index_array)",
                "    index_band.FlushCache()",
                "    index_dataset = None",
                "    print(\"Wrote \" + index_name + \" raster: \" + index_output_path)",
            ])

        if wants_flood:
            section_lines.extend([
                "",
                "# Flood detection mirrors the GeoGenie SarFlood module without",
                "# SNAP: the GRD measurement is geocoded through its embedded",
                "# GCPs, converted to a relative dB scale, and differenced",
                "# against the before scene. Calibration to sigma0 needs SNAP",
                "# and is deliberately skipped; the dB difference of two scenes",
                "# from the same orbit is still a usable flood signal.",
                "if measurement_path == \"\":",
                "    print(\"No Sentinel-1 GRD measurement GeoTIFF was found under\"",
                "          \" OUTPUT_DIR. Download a GRD product first.\")",
                "    sys.exit(1)",
                "",
                "def convert_to_db(source_raster_path, db_output_path):",
                "    source_dataset = gdal.Open(source_raster_path)",
                "    if source_dataset is None:",
                "        print(\"GDAL could not open the raster: \" + source_raster_path)",
                "        sys.exit(1)",
                "    source_band = source_dataset.GetRasterBand(1)",
                "    value_array = source_band.ReadAsArray().astype(numpy.float32)",
                "    band_nodata = source_band.GetNoDataValue()",
                "    valid_mask = value_array > 0",
                "    if band_nodata is not None:",
                "        valid_mask = numpy.logical_and(",
                "            valid_mask, value_array != numpy.float32(band_nodata))",
                "    with numpy.errstate(divide=\"ignore\", invalid=\"ignore\"):",
                "        db_array = 10.0 * numpy.log10(value_array)",
                "    db_array[numpy.logical_not(valid_mask)] = -9999.0",
                "    db_array[numpy.logical_not(numpy.isfinite(db_array))] = -9999.0",
                "    geotiff_driver = gdal.GetDriverByName(\"GTiff\")",
                "    db_dataset = geotiff_driver.Create(",
                "        db_output_path, source_dataset.RasterXSize,",
                "        source_dataset.RasterYSize, 1, gdal.GDT_Float32,",
                "        options=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
                "    db_dataset.SetGeoTransform(source_dataset.GetGeoTransform())",
                "    db_dataset.SetProjection(source_dataset.GetProjection())",
                "    db_band = db_dataset.GetRasterBand(1)",
                "    db_band.SetNoDataValue(-9999.0)",
                "    db_band.WriteArray(db_array)",
                "    db_band.FlushCache()",
                "    db_dataset = None",
                "    source_dataset = None",
                "    return db_output_path",
                "",
                "after_backscatter_path = os.path.join(",
                "    OUTPUT_DIR, \"flood_after_backscatter.tif\")",
                "if not os.path.exists(after_backscatter_path):",
                "    print(\"Geocoding the after measurement to EPSG:4326...\")",
                "    warped_dataset = gdal.Warp(",
                "        after_backscatter_path, measurement_path, dstSRS=\"EPSG:4326\",",
                "        format=\"GTiff\", outputType=gdal.GDT_Float32, dstNodata=0,",
                "        creationOptions=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
                "    if warped_dataset is None:",
                "        print(\"gdal.Warp failed to geocode: \" + measurement_path)",
                "        sys.exit(1)",
                "    warped_dataset = None",
                "after_db_path = os.path.join(OUTPUT_DIR, \"flood_after_db.tif\")",
                "if not os.path.exists(after_db_path):",
                "    convert_to_db(after_backscatter_path, after_db_path)",
                "",
                "if BEFORE_IMAGE_PATH == \"\":",
                "    print(\"BEFORE_IMAGE_PATH is not set. Flood detection compares\"",
                "          \" the downloaded scene against a pre-event scene that you\"",
                "          \" provide:\")",
                "    print(\"  1. Download a Sentinel-1 GRD scene of the same area\"",
                "          \" acquired BEFORE the flood event (same orbit if possible).\")",
                "    print(\"  2. Keep it OUTSIDE the output folder, for example next\"",
                "          \" to this script, so it is never mistaken for the after\"",
                "          \" scene.\")",
                "    print(\"  3. Set BEFORE_IMAGE_PATH in the PARAMETERS section to\"",
                "          \" the GRD zip, a backscatter GeoTIFF, or a *_db.tif of\"",
                "          \" that scene.\")",
                "    print(\"  4. Rerun this pipeline; the download is reused, not\"",
                "          \" repeated.\")",
                "    sys.exit(1)",
                "if not os.path.exists(BEFORE_IMAGE_PATH):",
                "    print(\"BEFORE_IMAGE_PATH does not exist: \" + BEFORE_IMAGE_PATH)",
                "    sys.exit(1)",
                "",
                "if BEFORE_IMAGE_PATH.lower().endswith(\".zip\"):",
                "    before_stem = os.path.basename(BEFORE_IMAGE_PATH)",
                "    before_stem = before_stem[:len(before_stem) - 4]",
                "    before_extract_directory = os.path.join(",
                "        os.path.dirname(BEFORE_IMAGE_PATH), before_stem)",
                "    if not (os.path.isdir(before_extract_directory)",
                "            and len(os.listdir(before_extract_directory)) > 0):",
                "        print(\"Extracting before scene: \" + BEFORE_IMAGE_PATH)",
                "        with zipfile.ZipFile(BEFORE_IMAGE_PATH, \"r\") as archive_handle:",
                "            geogenie_safe_extract_zip(archive_handle, before_extract_directory)",
                "    before_candidates = []",
                "    for walk_root, walk_directories, walk_file_names in os.walk(",
                "            before_extract_directory):",
                "        normalized_root = walk_root.replace(\"\\\\\", \"/\").lower()",
                "        if not normalized_root.endswith(\"/measurement\"):",
                "            continue",
                "        for walk_file_name in walk_file_names:",
                "            if walk_file_name.lower().endswith((\".tif\", \".tiff\")):",
                "                before_candidates.append(",
                "                    os.path.join(walk_root, walk_file_name))",
                "    before_measurement_path = \"\"",
                "    for candidate_path in sorted(before_candidates, reverse=True):",
                "        if \"-vv-\" in os.path.basename(candidate_path).lower():",
                "            before_measurement_path = candidate_path",
                "            break",
                "    if before_measurement_path == \"\" and before_candidates:",
                "        before_measurement_path = sorted(",
                "            before_candidates, reverse=True)[0]",
                "    if before_measurement_path == \"\":",
                "        print(\"No measurement GeoTIFF found in the before scene zip.\")",
                "        sys.exit(1)",
                "    before_backscatter_path = os.path.join(",
                "        OUTPUT_DIR, \"flood_before_backscatter.tif\")",
                "    if not os.path.exists(before_backscatter_path):",
                "        print(\"Geocoding the before measurement to EPSG:4326...\")",
                "        warped_dataset = gdal.Warp(",
                "            before_backscatter_path, before_measurement_path,",
                "            dstSRS=\"EPSG:4326\", format=\"GTiff\",",
                "            outputType=gdal.GDT_Float32, dstNodata=0,",
                "            creationOptions=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
                "        if warped_dataset is None:",
                "            print(\"gdal.Warp failed to geocode: \"",
                "                  + before_measurement_path)",
                "            sys.exit(1)",
                "        warped_dataset = None",
                "    before_working_path = before_backscatter_path",
                "else:",
                "    before_working_path = BEFORE_IMAGE_PATH",
                "",
                "if before_working_path.lower().endswith(\"_db.tif\"):",
                "    before_db_path = before_working_path",
                "else:",
                "    before_db_path = os.path.join(OUTPUT_DIR, \"flood_before_db.tif\")",
                "    if not os.path.exists(before_db_path):",
                "        convert_to_db(before_working_path, before_db_path)",
                "",
                "# Two separately geocoded acquisitions rarely share an exact pixel",
                "# grid, so the after raster is resampled onto the before raster's",
                "# extent and resolution through an in-memory VRT warp.",
                "before_dataset = gdal.Open(before_db_path)",
                "after_dataset = gdal.Open(after_db_path)",
                "if before_dataset is None or after_dataset is None:",
                "    print(\"GDAL could not open the dB rasters.\")",
                "    sys.exit(1)",
                "before_geotransform = before_dataset.GetGeoTransform()",
                "minimum_x = before_geotransform[0]",
                "maximum_y = before_geotransform[3]",
                "maximum_x = minimum_x + before_geotransform[1] * before_dataset.RasterXSize",
                "minimum_y = maximum_y + before_geotransform[5] * before_dataset.RasterYSize",
                "aligned_after_dataset = gdal.Warp(",
                "    \"\", after_dataset, format=\"VRT\",",
                "    dstSRS=before_dataset.GetProjection(),",
                "    outputBounds=(minimum_x, minimum_y, maximum_x, maximum_y),",
                "    width=before_dataset.RasterXSize,",
                "    height=before_dataset.RasterYSize,",
                "    dstNodata=-9999.0)",
                "if aligned_after_dataset is None:",
                "    print(\"gdal.Warp could not align the scenes. Check that the\"",
                "          \" before and after scenes overlap.\")",
                "    sys.exit(1)",
                "before_array = before_dataset.GetRasterBand(1).ReadAsArray().astype(",
                "    numpy.float32)",
                "after_array = aligned_after_dataset.GetRasterBand(1).ReadAsArray().astype(",
                "    numpy.float32)",
                "aligned_after_dataset = None",
                "after_dataset = None",
                "",
                "valid_mask = numpy.logical_and(",
                "    numpy.logical_and(",
                "        before_array != numpy.float32(-9999.0),",
                "        after_array != numpy.float32(-9999.0)),",
                "    numpy.logical_and(",
                "        numpy.isfinite(before_array), numpy.isfinite(after_array)))",
                "difference_array = after_array - before_array",
                "mask_array = numpy.full(before_array.shape, 255, dtype=numpy.uint8)",
                "mask_array[valid_mask] = 0",
                "flooded_mask = numpy.logical_and(",
                "    valid_mask, difference_array <= float(FLOOD_THRESHOLD_DB))",
                "mask_array[flooded_mask] = 1",
                "",
                "flood_mask_path = os.path.join(",
                "    OUTPUT_DIR, \"flood_mask_\" + end_date.strftime(\"%Y%m%d\") + \".tif\")",
                "geotiff_driver = gdal.GetDriverByName(\"GTiff\")",
                "mask_dataset = geotiff_driver.Create(",
                "    flood_mask_path, before_dataset.RasterXSize,",
                "    before_dataset.RasterYSize, 1, gdal.GDT_Byte,",
                "    options=[\"COMPRESS=DEFLATE\", \"TILED=YES\"])",
                "mask_dataset.SetGeoTransform(before_dataset.GetGeoTransform())",
                "mask_dataset.SetProjection(before_dataset.GetProjection())",
                "mask_band = mask_dataset.GetRasterBand(1)",
                "mask_band.SetNoDataValue(255)",
                "mask_band.WriteArray(mask_array)",
                "mask_band.FlushCache()",
                "mask_dataset = None",
                "before_dataset = None",
                "",
                "flooded_pixel_count = int(numpy.count_nonzero(mask_array == 1))",
                "valid_pixel_count = int(numpy.count_nonzero(valid_mask))",
                "if valid_pixel_count > 0:",
                "    flooded_percent = round(",
                "        flooded_pixel_count * 100.0 / valid_pixel_count, 2)",
                "    print(\"Flooded pixels: \" + str(flooded_pixel_count) + \" (\"",
                "          + str(flooded_percent) + \" percent of valid pixels)\")",
                "print(\"Wrote flood mask: \" + flood_mask_path)",
            ])

        remaining_names = []
        for analysis_name, lowered_name in zip(analysis_names, lowered_names):
            if ("ndvi" not in lowered_name and "ndwi" not in lowered_name
                    and "flood" not in lowered_name):
                remaining_names.append(analysis_name)
        if remaining_names:
            section_lines.extend([
                "",
                "# Analyses not embedded in generated pipelines: "
                + ", ".join(remaining_names) + ".",
            ])

        section_lines.append("")
        return section_lines

    def build_layout_export_section_lines(self, export_list, pipeline_name, section_rule):
        """Build the LAYOUT + EXPORT section lines for a generated pipeline.

        When the plan's export list asks for pdf or png the section embeds a
        real, self-contained PyQGIS implementation: it initialises a headless
        QgsApplication, loads the newest GeoTIFF under OUTPUT_DIR as the
        analysis result layer, loads templates/<pipeline_name>.qpt through
        QgsReadWriteContext, points every map item at the result layer and
        its extent, and exports dated PDF and/or PNG files into OUTPUT_DIR
        with QgsLayoutExporter. A missing template prints instructions
        instead of failing. Any other requested export formats keep a
        clear not-embedded note.

        :param export_list: The export format names from the plan dictionary.
        :type export_list: list
        :param pipeline_name: The sanitized pipeline name (file stem).
        :type pipeline_name: str
        :param section_rule: The comment rule line used between sections.
        :type section_rule: str

        :returns: The script lines for the LAYOUT + EXPORT section.
        :rtype: list
        """
        export_names = [str(export_item) for export_item in export_list]
        lowered_exports = [export_name.lower() for export_name in export_names]
        wants_pdf = any("pdf" in lowered_export for lowered_export in lowered_exports)
        wants_png = any("png" in lowered_export for lowered_export in lowered_exports)

        section_lines = [
            section_rule,
            "# LAYOUT + EXPORT",
            section_rule,
            "print(\"GEOGENIE_PROGRESS 95 Building map layout and exports\")",
        ]

        if not wants_pdf and not wants_png:
            section_lines.extend([
                "# No pdf or png export requested, so no layout is applied.",
                "# Requested exports: "
                + (", ".join(export_names) or "none requested") + ".",
                "",
            ])
            return section_lines

        section_lines.extend([
            "TEMPLATE_PATH = os.path.join(BASE_DIR, \"templates\", "
            + repr(pipeline_name + ".qpt") + ")",
            "if not os.path.exists(TEMPLATE_PATH):",
            "    print(\"Layout template not found: \" + TEMPLATE_PATH)",
            "    print(\"Create it in GeoGenie (approve the plan again or use the\")",
            "    print(\"Pipeline tab Edit Layout button), then rerun this pipeline\")",
            "    print(\"to export the map.\")",
            "else:",
            "    from qgis.core import (",
            "        QgsApplication,",
            "        QgsLayoutExporter,",
            "        QgsLayoutItemMap,",
            "        QgsPrintLayout,",
            "        QgsProject,",
            "        QgsRasterLayer,",
            "        QgsReadWriteContext,",
            "    )",
            "    from qgis.PyQt.QtXml import QDomDocument",
            "",
            "    qgis_application = QgsApplication([], False)",
            "    qgis_application.initQgis()",
            "",
            "    export_project = QgsProject.instance()",
            "",
            "    # The newest GeoTIFF under OUTPUT_DIR is taken as the analysis",
            "    # result layer for the exported map.",
            "    newest_result_path = \"\"",
            "    newest_result_time = 0.0",
            "    for result_file_name in os.listdir(OUTPUT_DIR):",
            "        if result_file_name.lower().endswith(\".tif\"):",
            "            result_file_path = os.path.join(OUTPUT_DIR, result_file_name)",
            "            result_file_time = os.path.getmtime(result_file_path)",
            "            if result_file_time > newest_result_time:",
            "                newest_result_time = result_file_time",
            "                newest_result_path = result_file_path",
            "",
            "    result_layer = None",
            "    if newest_result_path == \"\":",
            "        print(\"No result GeoTIFF found in \" + OUTPUT_DIR",
            "              + \"; the map keeps the template extent.\")",
            "    else:",
            "        result_layer = QgsRasterLayer(",
            "            newest_result_path,",
            "            os.path.splitext(os.path.basename(newest_result_path))[0])",
            "        if result_layer.isValid():",
            "            export_project.addMapLayer(result_layer)",
            "        else:",
            "            print(\"Could not load result raster: \" + newest_result_path)",
            "            result_layer = None",
            "",
            "    template_document = QDomDocument()",
            "    with open(TEMPLATE_PATH, \"r\", encoding=\"utf-8\") as template_file:",
            "        template_document.setContent(template_file.read())",
            "    export_layout = QgsPrintLayout(export_project)",
            "    export_layout.loadFromTemplate(template_document, QgsReadWriteContext())",
            "",
            "    if result_layer is not None:",
            "        for layout_item in export_layout.items():",
            "            if isinstance(layout_item, QgsLayoutItemMap):",
            "                layout_item.setLayers([result_layer])",
            "                layout_item.setExtent(result_layer.extent())",
            "",
            "    layout_exporter = QgsLayoutExporter(export_layout)",
            "    export_stamp = end_date.strftime(\"%Y%m%d\")",
        ])

        if wants_pdf:
            section_lines.extend([
                "",
                "    pdf_export_path = os.path.join(",
                "        OUTPUT_DIR, " + repr(pipeline_name + "_map_")
                + " + export_stamp + \".pdf\")",
                "    pdf_result = layout_exporter.exportToPdf(",
                "        pdf_export_path, QgsLayoutExporter.PdfExportSettings())",
                "    if pdf_result == QgsLayoutExporter.Success:",
                "        print(\"Exported PDF map: \" + pdf_export_path)",
                "    else:",
                "        print(\"PDF export failed with code \" + str(pdf_result))",
            ])

        if wants_png:
            section_lines.extend([
                "",
                "    png_export_path = os.path.join(",
                "        OUTPUT_DIR, " + repr(pipeline_name + "_map_")
                + " + export_stamp + \".png\")",
                "    png_result = layout_exporter.exportToImage(",
                "        png_export_path, QgsLayoutExporter.ImageExportSettings())",
                "    if png_result == QgsLayoutExporter.Success:",
                "        print(\"Exported PNG map: \" + png_export_path)",
                "    else:",
                "        print(\"PNG export failed with code \" + str(png_result))",
            ])

        section_lines.extend([
            "",
            "    qgis_application.exitQgis()",
        ])

        remaining_exports = []
        for export_name, lowered_export in zip(export_names, lowered_exports):
            if "pdf" not in lowered_export and "png" not in lowered_export:
                remaining_exports.append(export_name)
        if remaining_exports:
            section_lines.extend([
                "",
                "# Export formats not embedded in generated pipelines: "
                + ", ".join(remaining_exports) + ".",
            ])

        section_lines.append("")
        return section_lines

    def generate_pipeline(self, plan_dictionary):
        """Write the pipeline script and context JSON for an approved plan.

        Both files land in the configured pipeline save path, which is created
        when missing. The script is a fully working standalone program: only
        stdlib, requests, osgeo/gdal, and numpy are hard requirements, while
        osmnx and landsatxplore sit behind import guards carrying their pip
        commands, and nothing is imported from the GeoGenie plugin package.
        Every section is real: health check (credentials, disk, internet,
        paths), source-specific scene download with idempotent archive reuse,
        product extraction and band location, OSM GeoPackage fetch, boundary
        cutline clipping, NDVI/NDWI/flood analysis, and template based
        PDF/PNG map export. The PARAMETERS section is editable and dates are
        always computed dynamically.

        :param plan_dictionary: The approved plan. The optional key
            original_prompt carries the user prompt into the context JSON.
        :type plan_dictionary: dict

        :returns: A tuple of (pipeline script path, context file path).
        :rtype: tuple
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        output_save_path = self.settings_manager.get_output_save_path()
        os.makedirs(pipeline_save_path, exist_ok=True)

        pipeline_name = self.sanitize_pipeline_name(
            plan_dictionary.get("pipeline_name", "untitled_pipeline"))

        original_prompt = str(plan_dictionary.get("original_prompt", ""))
        source_name = str(plan_dictionary.get("source", ""))
        area_name = str(plan_dictionary.get("area", ""))
        time_intent_text = str(plan_dictionary.get("time_intent", ""))
        time_intent_days = self.resolve_time_intent_days(
            plan_dictionary.get("time_intent", 30))
        offset_days = self.coerce_plan_integer(plan_dictionary.get("offset_days", 0), 0)
        cloud_cover_max = self.coerce_plan_integer(
            plan_dictionary.get("cloud_cover_max", 20), 20)
        analysis_list = list(plan_dictionary.get("analysis", []))
        osm_layers_list = list(plan_dictionary.get("osm_layers", []))
        export_list = list(plan_dictionary.get("export", []))
        schedule_value = plan_dictionary.get("schedule", "none")
        created_at_text = datetime.now().isoformat()

        layout_template_relative_path = "templates/" + pipeline_name + ".qpt"

        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)

        prompt_for_header = original_prompt.replace("\n", " ").replace("\r", " ")
        section_rule = "# " + "-" * 69

        lowered_source = source_name.lower()
        credential_profile = self.credential_profile_for_source(source_name)
        normalized_osm_layers = self.normalize_osm_layer_names(osm_layers_list)
        lowered_analysis_names = [
            str(analysis_item).lower() for analysis_item in analysis_list]
        wants_optical_index = any(
            "ndvi" in lowered_name or "ndwi" in lowered_name
            for lowered_name in lowered_analysis_names)
        wants_flood = any(
            "flood" in lowered_name for lowered_name in lowered_analysis_names)
        embeds_network_download = (
            "sentinel" in lowered_source or "landsat" in lowered_source)

        script_lines = [
            "# -*- coding: utf-8 -*-",
            "# =====================================================================",
            "#  GeoGenie pipeline: " + pipeline_name,
            "#  Auto-generated by GeoGenie on " + created_at_text + ".",
            "#  Original prompt: " + prompt_for_header,
            "#",
            "#  WARNING: This file is auto-generated. Only the PARAMETERS section",
            "#  is meant to be edited by hand. Approving a plan with the same",
            "#  pipeline name in GeoGenie overwrites this file.",
            "# =====================================================================",
            "",
            "import os",
            "import re",
            "import shutil",
            "import socket",
            "import sys",
            "import tarfile",
            "import zipfile",
            "from datetime import datetime, timedelta",
        ]
        if embeds_network_download:
            script_lines.extend([
                "",
                "import requests",
            ])
        script_lines.extend([
            "",
            "# Line buffering keeps GEOGENIE_PROGRESS markers flowing live when",
            "# the pipeline runs through a pipe (the GeoGenie run worker).",
            "if hasattr(sys.stdout, \"reconfigure\"):",
            "    sys.stdout.reconfigure(line_buffering=True)",
            "",
            "",
            "def geogenie_is_within_directory(directory, target_path):",
            "    \"\"\"Return whether target_path resolves inside directory.\"\"\"",
            "    real_directory = os.path.realpath(directory)",
            "    real_target = os.path.realpath(target_path)",
            "    common_prefix = os.path.commonpath([real_directory, real_target])",
            "    return common_prefix == real_directory",
            "",
            "",
            "def geogenie_safe_extract_zip(zip_handle, extract_directory):",
            "    \"\"\"Extract a zip member by member, rejecting path traversal.\"\"\"",
            "    for member_name in zip_handle.namelist():",
            "        member_target = os.path.join(extract_directory, member_name)",
            "        if not geogenie_is_within_directory(extract_directory, member_target):",
            "            raise ValueError(",
            "                \"Unsafe path in archive (path traversal blocked): \"",
            "                + member_name)",
            "        zip_handle.extract(member_name, extract_directory)",
            "",
            "",
            "def geogenie_safe_extract_tar(tar_handle, extract_directory):",
            "    \"\"\"Extract a tar member by member, rejecting path traversal.\"\"\"",
            "    supports_data_filter = hasattr(tarfile, \"data_filter\")",
            "    for member in tar_handle.getmembers():",
            "        member_target = os.path.join(extract_directory, member.name)",
            "        if not geogenie_is_within_directory(extract_directory, member_target):",
            "            raise ValueError(",
            "                \"Unsafe path in archive (path traversal blocked): \"",
            "                + member.name)",
            "        if supports_data_filter:",
            "            tar_handle.extract(member, extract_directory, filter=\"data\")",
            "        else:",
            "            tar_handle.extract(member, extract_directory)",
            "",
            section_rule,
            "# PARAMETERS (editable)",
            section_rule,
            "BASE_DIR = " + repr(pipeline_save_path),
            "OUTPUT_DIR = " + repr(output_save_path),
            "AREA = " + repr(area_name),
            "TIME_INTENT = " + str(time_intent_days)
            + "  # search window length in days (" + time_intent_text + ")",
            "OFFSET_DAYS = " + str(offset_days)
            + "  # days to step back from today for the window end",
            "CLOUD_MAX = " + str(cloud_cover_max)
            + "  # maximum acceptable cloud cover percent",
        ])
        if wants_flood:
            script_lines.extend([
                "",
                "# REQUIRED for flood analysis: the pre-event Sentinel-1 scene",
                "# this pipeline compares against. Point it at a GRD product zip,",
                "# a backscatter GeoTIFF, or an already converted *_db.tif. Keep",
                "# the file OUTSIDE OUTPUT_DIR so it is never mistaken for the",
                "# newly downloaded after scene. The pipeline stops with",
                "# instructions while this is empty.",
                "BEFORE_IMAGE_PATH = \"\"",
                "FLOOD_THRESHOLD_DB = -3.0"
                + "  # dB drop at or below which a pixel counts as flooded",
            ])
        script_lines.extend(
            self.build_credential_parameter_lines(credential_profile))
        script_lines.extend([
            "",
            section_rule,
            "# DYNAMIC DATES (never hardcoded)",
            section_rule,
            "end_date = datetime.now() - timedelta(days=OFFSET_DAYS)",
            "start_date = end_date - timedelta(days=TIME_INTENT)",
            "",
            "print(\"GeoGenie pipeline: " + pipeline_name + "\")",
            "print(\"Search window: \" + start_date.strftime(\"%Y-%m-%d\")",
            "      + \" to \" + end_date.strftime(\"%Y-%m-%d\"))",
            "",
        ])

        script_lines.extend(
            self.build_health_check_section_lines(credential_profile, section_rule))

        script_lines.extend(
            self.build_download_section_lines(source_name, section_rule))

        script_lines.extend(
            self.build_load_layers_section_lines(
                wants_optical_index, wants_flood, section_rule))

        script_lines.extend(
            self.build_fetch_osm_section_lines(normalized_osm_layers, section_rule))

        script_lines.extend(
            self.build_clip_section_lines(
                normalized_osm_layers, wants_optical_index, section_rule))

        script_lines.extend(
            self.build_analysis_section_lines(analysis_list, section_rule))

        script_lines.extend(
            self.build_layout_export_section_lines(
                export_list, pipeline_name, section_rule))

        script_lines.extend([
            "print(\"GEOGENIE_PROGRESS 100 Complete\")",
            "print(\"GeoGenie pipeline " + pipeline_name + " finished.\")",
            "",
        ])

        with open(pipeline_script_path, "w", encoding="utf-8") as script_file:
            script_file.write("\n".join(script_lines))

        pipeline_context = {
            "original_prompt": original_prompt,
            "source": source_name,
            "area": area_name,
            "time_intent": time_intent_text,
            "offset_days": offset_days,
            "cloud_cover_max": cloud_cover_max,
            "analysis": analysis_list,
            "osm_layers": osm_layers_list,
            "export": export_list,
            "base_dir": pipeline_save_path,
            "output_dir": output_save_path,
            "layout_template": layout_template_relative_path,
            "pipeline_name": pipeline_name,
            "created_at": created_at_text,
            "last_run": None,
            "last_run_status": None,
            "schedule": schedule_value,
        }

        with open(context_file_path, "w", encoding="utf-8") as context_file:
            json.dump(pipeline_context, context_file, indent=2)

        return pipeline_script_path, context_file_path

    def read_pipeline_context(self, pipeline_name):
        """Load and return the context dictionary for a saved pipeline.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The parsed context dictionary.
        :rtype: dict

        :raises FileNotFoundError: When the context file does not exist.
        """
        context_file_path = os.path.join(
            self.settings_manager.get_pipeline_save_path(),
            pipeline_name + self.context_file_suffix)
        with open(context_file_path, "r", encoding="utf-8") as context_file:
            return json.load(context_file)

    def read_pipeline_source(self, pipeline_name):
        """Return the source text of a saved pipeline script.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The pipeline script source code.
        :rtype: str

        :raises FileNotFoundError: When the script does not exist.
        """
        pipeline_script_path = os.path.join(
            self.settings_manager.get_pipeline_save_path(), pipeline_name + ".py")
        with open(pipeline_script_path, "r", encoding="utf-8") as script_file:
            return script_file.read()

    def list_pipelines(self):
        """Return the saved pipelines found in the pipeline save path.

        A pipeline counts only when both the .py script and the matching
        .context.json exist. Scheduler scripts are skipped. Each entry is a
        dictionary with name, created_at, last_run, and last_run_status.

        :returns: Pipeline entries sorted by created_at, newest first.
        :rtype: list
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_entries = []
        if not os.path.isdir(pipeline_save_path):
            return pipeline_entries

        for file_name in os.listdir(pipeline_save_path):
            if not file_name.endswith(".py"):
                continue
            if file_name.endswith(self.scheduler_file_suffix):
                continue
            pipeline_name = file_name[:len(file_name) - 3]
            context_file_path = os.path.join(
                pipeline_save_path, pipeline_name + self.context_file_suffix)
            if not os.path.exists(context_file_path):
                continue
            try:
                with open(context_file_path, "r", encoding="utf-8") as context_file:
                    pipeline_context = json.load(context_file)
            except (OSError, json.JSONDecodeError):
                continue
            pipeline_entries.append({
                "name": pipeline_name,
                "created_at": pipeline_context.get("created_at", ""),
                "last_run": pipeline_context.get("last_run"),
                "last_run_status": pipeline_context.get("last_run_status"),
            })

        pipeline_entries.sort(key=lambda entry: str(entry["created_at"]), reverse=True)
        return pipeline_entries

    def delete_pipeline(self, pipeline_name):
        """Remove a pipeline script, its context, and any scheduler script.

        Confirmation is the UI's responsibility; this method just deletes.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str

        :returns: The list of file paths that were removed.
        :rtype: list
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        candidate_paths = [
            os.path.join(pipeline_save_path, pipeline_name + ".py"),
            os.path.join(pipeline_save_path, pipeline_name + self.context_file_suffix),
            os.path.join(pipeline_save_path, pipeline_name + self.scheduler_file_suffix),
        ]
        removed_paths = []
        for candidate_path in candidate_paths:
            if os.path.exists(candidate_path):
                os.remove(candidate_path)
                removed_paths.append(candidate_path)
        return removed_paths

    def locate_qgis_python(self):
        """Find the QGIS Python interpreter to run pipelines with.

        Inside QGIS on Windows sys.executable points at qgis-bin.exe in the
        QGIS bin directory, not at a Python interpreter, so launching
        sys.executable directly would just open another QGIS. The QGIS bin
        directory does however ship a Python entry point, so this method
        checks, in order: python-qgis.bat and python-qgis-ltr.bat (the OSGeo4W
        wrappers that set up PATH and PYTHONPATH before invoking Python),
        then python3.exe / python3 / python.exe sitting next to the
        executable (standalone installer and Linux/macOS layouts). The first
        path that exists wins. When nothing matches, sys.executable itself is
        returned as the last resort, which is correct whenever this code runs
        under a plain Python interpreter.

        :returns: The path of the Python interpreter to launch.
        :rtype: str
        """
        executable_directory = os.path.dirname(sys.executable)
        candidate_interpreters = [
            os.path.join(executable_directory, "python-qgis.bat"),
            os.path.join(executable_directory, "python-qgis-ltr.bat"),
            os.path.join(executable_directory, "python3.exe"),
            os.path.join(executable_directory, "python3"),
            os.path.join(executable_directory, "python.exe"),
        ]
        for candidate_path in candidate_interpreters:
            if os.path.exists(candidate_path):
                return candidate_path
        return sys.executable

    def run_pipeline(self, pipeline_name, line_callback=None):
        """Run a saved pipeline through subprocess and stream its output.

        The pipeline script is executed with the QGIS Python interpreter found
        by locate_qgis_python. Stdout and stderr are merged and delivered line
        by line to line_callback as they arrive. After the process exits the
        pipeline's context JSON is updated with last_run and last_run_status.

        This call blocks until the subprocess finishes, so the UI must invoke
        it through PipelineRunWorker rather than on the main thread.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str
        :param line_callback: Optional callable invoked with each output line.
        :type line_callback: callable

        :returns: The subprocess exit code.
        :rtype: int

        :raises FileNotFoundError: When the pipeline script does not exist.
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        if not os.path.exists(pipeline_script_path):
            raise FileNotFoundError("Pipeline script not found: " + pipeline_script_path)

        python_interpreter_path = self.locate_qgis_python()
        if line_callback is not None:
            line_callback("Using interpreter: " + python_interpreter_path)

        creation_flags = 0
        if os.name == "nt":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        pipeline_process = subprocess.Popen(
            [python_interpreter_path, pipeline_script_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=pipeline_save_path,
            text=True,
            creationflags=creation_flags)

        for output_line in pipeline_process.stdout:
            if line_callback is not None:
                line_callback(output_line.rstrip())
        exit_code = pipeline_process.wait()

        if exit_code == 0:
            run_status_text = "success"
        else:
            run_status_text = "failed (exit " + str(exit_code) + ")"

        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)
        try:
            with open(context_file_path, "r", encoding="utf-8") as context_file:
                pipeline_context = json.load(context_file)
            pipeline_context["last_run"] = datetime.now().isoformat()
            pipeline_context["last_run_status"] = run_status_text
            with open(context_file_path, "w", encoding="utf-8") as context_file:
                json.dump(pipeline_context, context_file, indent=2)
        except (OSError, json.JSONDecodeError):
            if line_callback is not None:
                line_callback("Warning: could not update " + context_file_path)

        return exit_code

    def generate_scheduler_script(self, pipeline_name, schedule_type, day_value, time_text):
        """Write a standalone scheduler script for a saved pipeline.

        The script performs a health check (credential environment variables,
        5 GB free disk space, internet reachability, expected paths), loads
        the pipeline context, computes the dynamic date window, runs the
        pipeline headlessly, records last_run in the context, and ends with a
        comment block describing Windows Task Scheduler and cron registration.
        GeoGenie never executes this script in the background; the user
        registers it with their own scheduler.

        :param pipeline_name: The pipeline name (file stem).
        :type pipeline_name: str
        :param schedule_type: One of "Daily", "Weekly", or "Monthly".
        :type schedule_type: str
        :param day_value: Weekday name for Weekly, day-of-month text for
            Monthly, ignored for Daily.
        :type day_value: str
        :param time_text: Run time as "HH:MM" 24 hour text.
        :type time_text: str

        :returns: The path of the scheduler script that was written.
        :rtype: str

        :raises FileNotFoundError: When the pipeline or its context is missing.
        """
        pipeline_save_path = self.settings_manager.get_pipeline_save_path()
        pipeline_script_path = os.path.join(pipeline_save_path, pipeline_name + ".py")
        context_file_path = os.path.join(
            pipeline_save_path, pipeline_name + self.context_file_suffix)
        if not os.path.exists(pipeline_script_path):
            raise FileNotFoundError("Pipeline script not found: " + pipeline_script_path)
        if not os.path.exists(context_file_path):
            raise FileNotFoundError("Context file not found: " + context_file_path)

        pipeline_context = self.read_pipeline_context(pipeline_name)
        output_save_path = pipeline_context.get(
            "output_dir", self.settings_manager.get_output_save_path())
        time_intent_days = self.resolve_time_intent_days(
            pipeline_context.get("time_intent", 30))

        time_parts = str(time_text).split(":")
        run_hour = self.coerce_plan_integer(time_parts[0], 6)
        if len(time_parts) > 1:
            run_minute = self.coerce_plan_integer(time_parts[1], 0)
        else:
            run_minute = 0

        if schedule_type == "Weekly":
            schedule_description = "Weekly on " + str(day_value) + " at " + time_text
            if str(day_value) in self.weekday_names:
                cron_weekday = str(
                    self.cron_weekday_numbers[self.weekday_names.index(str(day_value))])
            else:
                cron_weekday = "1"
            cron_line = str(run_minute) + " " + str(run_hour) + " * * " + cron_weekday
        elif schedule_type == "Monthly":
            month_day = str(self.coerce_plan_integer(day_value, 1))
            schedule_description = "Monthly on day " + month_day + " at " + time_text
            cron_line = str(run_minute) + " " + str(run_hour) + " " + month_day + " * *"
        else:
            schedule_description = "Daily at " + time_text
            cron_line = str(run_minute) + " " + str(run_hour) + " * * *"

        scheduler_script_path = os.path.join(
            pipeline_save_path, pipeline_name + self.scheduler_file_suffix)
        suggested_interpreter_path = self.locate_qgis_python()
        generated_at_text = datetime.now().isoformat()

        scheduler_lines = [
            "# -*- coding: utf-8 -*-",
            "# =====================================================================",
            "#  GeoGenie scheduler script for pipeline: " + pipeline_name,
            "#  Auto-generated by GeoGenie on " + generated_at_text + ".",
            "#  Intended schedule: " + schedule_description,
            "#",
            "#  GeoGenie never runs this script in the background. Register it",
            "#  with Windows Task Scheduler or cron yourself; setup notes are at",
            "#  the bottom of this file.",
            "# =====================================================================",
            "",
            "import json",
            "import os",
            "import shutil",
            "import socket",
            "import subprocess",
            "import sys",
            "from datetime import datetime, timedelta",
            "",
            "PIPELINE_DIR = " + repr(pipeline_save_path),
            "PIPELINE_SCRIPT = os.path.join(PIPELINE_DIR, " + repr(pipeline_name + ".py") + ")",
            "CONTEXT_FILE = os.path.join(PIPELINE_DIR, "
            + repr(pipeline_name + self.context_file_suffix) + ")",
            "OUTPUT_DIR = " + repr(output_save_path),
            "TIME_INTENT_DAYS = " + str(time_intent_days)
            + "  # resolved from the context time_intent at generation time",
            "MINIMUM_FREE_BYTES = 5 * 1024 * 1024 * 1024",
            "",
            "print(\"GeoGenie scheduler run started: \"",
            "      + datetime.now().strftime(\"%Y-%m-%d %H:%M:%S\"))",
            "",
            "# ---------------------------------------------------------------------",
            "# HEALTH CHECK",
            "# ---------------------------------------------------------------------",
            "health_failures = []",
            "",
            "copernicus_username = os.environ.get(\"GEOGENIE_COPERNICUS_USER\", \"\")",
            "copernicus_password = os.environ.get(\"GEOGENIE_COPERNICUS_PASSWORD\", \"\")",
            "if copernicus_username == \"\" or copernicus_password == \"\":",
            "    print(\"WARNING: Copernicus credentials are not set in the\"",
            "          \" environment. Recommended for scheduled runs: set the\"",
            "          \" GEOGENIE_COPERNICUS_USER and GEOGENIE_COPERNICUS_PASSWORD\"",
            "          \" environment variables. Otherwise the pipeline script uses\"",
            "          \" whatever you pasted into its EMBEDDED_ credential\"",
            "          \" constants, and fails the health check if those are empty\"",
            "          \" too.\")",
            "",
            "if not os.path.exists(PIPELINE_SCRIPT):",
            "    health_failures.append(\"Pipeline script not found: \" + PIPELINE_SCRIPT)",
            "if not os.path.exists(CONTEXT_FILE):",
            "    health_failures.append(\"Context file not found: \" + CONTEXT_FILE)",
            "if not os.path.isdir(OUTPUT_DIR):",
            "    health_failures.append(\"Output directory not found: \" + OUTPUT_DIR)",
            "",
            "if os.path.isdir(OUTPUT_DIR):",
            "    free_disk_bytes = shutil.disk_usage(OUTPUT_DIR).free",
            "    if free_disk_bytes < MINIMUM_FREE_BYTES:",
            "        health_failures.append(",
            "            \"Less than 5 GB free on the output drive: \"",
            "            + str(free_disk_bytes) + \" bytes available.\")",
            "",
            "connection_test_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)",
            "connection_test_socket.settimeout(5)",
            "try:",
            "    connection_test_socket.connect((\"8.8.8.8\", 53))",
            "except OSError:",
            "    health_failures.append(",
            "        \"No internet connection: could not reach 8.8.8.8 on port 53.\")",
            "finally:",
            "    connection_test_socket.close()",
            "",
            "if health_failures:",
            "    for failure_message in health_failures:",
            "        print(\"HEALTH CHECK FAILED: \" + failure_message)",
            "    sys.exit(1)",
            "print(\"Health check passed.\")",
            "",
            "# ---------------------------------------------------------------------",
            "# LOAD CONTEXT",
            "# ---------------------------------------------------------------------",
            "with open(CONTEXT_FILE, \"r\", encoding=\"utf-8\") as context_file:",
            "    pipeline_context = json.load(context_file)",
            "print(\"Loaded context for pipeline: \"",
            "      + str(pipeline_context.get(\"pipeline_name\", \"\")))",
            "",
            "# ---------------------------------------------------------------------",
            "# DYNAMIC DATES (never hardcoded)",
            "# ---------------------------------------------------------------------",
            "offset_days = int(pipeline_context.get(\"offset_days\", 0))",
            "end_date = datetime.now() - timedelta(days=offset_days)",
            "start_date = end_date - timedelta(days=TIME_INTENT_DAYS)",
            "print(\"Search window: \" + start_date.strftime(\"%Y-%m-%d\")",
            "      + \" to \" + end_date.strftime(\"%Y-%m-%d\"))",
            "",
            "# ---------------------------------------------------------------------",
            "# HEADLESS PIPELINE RUN",
            "# ---------------------------------------------------------------------",
            "completed_process = subprocess.run(",
            "    [sys.executable, PIPELINE_SCRIPT], cwd=PIPELINE_DIR)",
            "",
            "if completed_process.returncode == 0:",
            "    run_status_text = \"success\"",
            "else:",
            "    run_status_text = \"failed (exit \" + str(completed_process.returncode) + \")\"",
            "pipeline_context[\"last_run\"] = datetime.now().isoformat()",
            "pipeline_context[\"last_run_status\"] = run_status_text",
            "with open(CONTEXT_FILE, \"w\", encoding=\"utf-8\") as context_file:",
            "    json.dump(pipeline_context, context_file, indent=2)",
            "print(\"Scheduler run finished: \" + run_status_text)",
            "sys.exit(completed_process.returncode)",
            "",
            "# =====================================================================",
            "#  SCHEDULING NOTES",
            "#",
            "#  Windows Task Scheduler:",
            "#    1. Open Task Scheduler and choose Create Basic Task.",
            "#    2. Trigger: " + schedule_description + ".",
            "#    3. Action: Start a program.",
            "#       Program/script: " + suggested_interpreter_path,
            "#       Add arguments:  \"" + scheduler_script_path + "\"",
            "#    4. Finish, then in the task properties enable",
            "#       \"Run whether user is logged on or not\" if desired.",
            "#",
            "#  cron (Linux/macOS):",
            "#    " + cron_line + " python3 \"" + scheduler_script_path + "\"",
            "# =====================================================================",
            "",
        ]

        with open(scheduler_script_path, "w", encoding="utf-8") as scheduler_file:
            scheduler_file.write("\n".join(scheduler_lines))

        return scheduler_script_path


class PipelineRunWorker(QThread):
    """Run PipelineManager.run_pipeline on a background thread.

    The QGIS main thread stays responsive while the subprocess runs. Output
    lines stream through the output_line signal as they arrive, run_completed
    delivers the exit code, and run_failed delivers any exception text.
    Generated pipelines print "GEOGENIE_PROGRESS <percent> <stage>" markers at
    section boundaries; those lines are parsed into the progress signal and
    re-emitted on output_line as the stage text alone, never the raw marker.
    """

    progress_marker_prefix = "GEOGENIE_PROGRESS "

    output_line = pyqtSignal(str)
    progress = pyqtSignal(int, str)
    run_completed = pyqtSignal(int)
    run_failed = pyqtSignal(str)

    def __init__(self, pipeline_name, pipeline_manager=None, parent=None):
        """Construct the worker.

        :param pipeline_name: The pipeline name (file stem) to run.
        :type pipeline_name: str
        :param pipeline_manager: Optional shared PipelineManager. A new one is
            created when none is supplied.
        :type pipeline_manager: PipelineManager
        """
        super(PipelineRunWorker, self).__init__(parent)
        self.pipeline_name = pipeline_name
        if pipeline_manager is None:
            self.pipeline_manager = PipelineManager()
        else:
            self.pipeline_manager = pipeline_manager

    def handle_output_line(self, output_text):
        """Route one subprocess line to the progress or output_line signal.

        Lines starting with the progress marker prefix are split into a
        percent and a stage description; the percent and stage go out on the
        progress signal and the stage text alone goes to the log. A marker
        line whose percent does not parse falls through to the log unchanged.

        :param output_text: One stripped line of subprocess output.
        :type output_text: str
        """
        if output_text.startswith(self.progress_marker_prefix):
            marker_body = output_text[len(self.progress_marker_prefix):]
            percent_text, separator, stage_text = marker_body.partition(" ")
            try:
                percent_value = int(percent_text)
            except ValueError:
                self.output_line.emit(output_text)
                return
            stage_text = stage_text.strip()
            self.progress.emit(percent_value, stage_text)
            if stage_text:
                self.output_line.emit(stage_text)
            return
        self.output_line.emit(output_text)

    def run(self):
        """Run the pipeline and emit either run_completed or run_failed."""
        try:
            exit_code = self.pipeline_manager.run_pipeline(
                self.pipeline_name, line_callback=self.handle_output_line)
            self.run_completed.emit(exit_code)
        except Exception as run_error:
            self.run_failed.emit(str(run_error))
