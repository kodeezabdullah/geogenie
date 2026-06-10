# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie SatFetcher
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 Satellite and DEM scene search and download. All network access is user
 triggered; nothing here runs on startup.

 Copernicus path taken, and why:
 The legacy sentinelsat flow targets the SciHub or Apihub DHuS API, which has
 been retired. The Copernicus Data Space Ecosystem replaced it and does not
 expose a DHuS endpoint, so sentinelsat cannot authenticate or search against
 it. GeoGenie therefore searches Sentinel-1 and Sentinel-2 through the public
 Data Space STAC API at https://catalogue.dataspace.copernicus.eu/stac and
 downloads products from the OData endpoint at
 https://catalogue.dataspace.copernicus.eu/odata/v1 using a bearer token
 obtained from the Keycloak identity service at
 https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token
 with the stored Copernicus username and password. Only the requests library
 is needed for this path; sentinelsat is not used. The dependency checker still
 lists sentinelsat because later phases and user written pipelines may want it.

 Landsat 8 and 9 use landsatxplore against USGS Earth Explorer with the stored
 USGS credentials. ASTER GDEM granules are searched through the NASA Earthdata
 CMR API at https://cmr.earthdata.nasa.gov/search/granules.json and downloaded
 from the returned data links using the stored USGS or Earthdata credentials;
 an Earthdata Login account that has accepted the LP DAAC data agreement is
 required.
"""

import os

import requests

from qgis.PyQt.QtCore import QThread, pyqtSignal


sentinel_2_source_name = "Sentinel-2"
sentinel_1_source_name = "Sentinel-1"
landsat_source_name = "Landsat-8/9"
aster_source_name = "ASTER"

supported_source_names = [
    sentinel_2_source_name,
    sentinel_1_source_name,
    landsat_source_name,
    aster_source_name,
]

landsatxplore_pip_command = "python -m pip install landsatxplore"

nominatim_search_url = "https://nominatim.openstreetmap.org/search"
nominatim_user_agent = "GeoGenie-QGIS-Plugin/1.0 (geospatial automation)"

copernicus_stac_search_url = (
    "https://catalogue.dataspace.copernicus.eu/stac/search")
copernicus_odata_download_url = (
    "https://catalogue.dataspace.copernicus.eu/odata/v1/Products({product_id})/$value")
copernicus_token_url = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/"
    "openid-connect/token")
copernicus_token_client_id = "cdse-public"

copernicus_collection_for_source = {
    sentinel_2_source_name: "SENTINEL-2",
    sentinel_1_source_name: "SENTINEL-1",
}

cmr_granule_search_url = "https://cmr.earthdata.nasa.gov/search/granules.json"
aster_gdem_short_name = "ASTGTM"

geocode_timeout_seconds = 30
search_timeout_seconds = 60
token_timeout_seconds = 30
download_chunk_bytes = 1024 * 1024


def require_landsatxplore():
    """Import and return landsatxplore, raising a descriptive error if missing.

    :returns: The imported landsatxplore api and EarthExplorer classes wrapper.
    :rtype: module

    :raises ImportError: When landsatxplore is not installed.
    """
    try:
        import landsatxplore
    except ImportError:
        raise ImportError(
            "The landsatxplore library is required for Landsat downloads but "
            "is not installed. Install it with: " + landsatxplore_pip_command)
    return landsatxplore


class SatFetcher:
    """Search and download satellite scenes and DEM granules.

    One uniform interface, search_scenes and download_scene, covers every
    supported source. Area names are resolved to bounding boxes through OSM
    Nominatim. Authentication failures raise descriptive exceptions naming the
    Settings field to check rather than leaking raw HTTP errors. Missing
    optional libraries raise ImportError carrying the exact pip command.
    """

    def __init__(self, settings_manager):
        """Construct the satellite fetcher.

        :param settings_manager: Shared SettingsManager used to read endpoints
            credentials and the output save path.
        :type settings_manager: SettingsManager
        """
        self.settings_manager = settings_manager

    def geocode_area_to_bounding_box(self, area_name):
        """Resolve a free text area name to a bounding box through Nominatim.

        :param area_name: The free text area of interest.
        :type area_name: str

        :returns: A tuple of (min_longitude, min_latitude, max_longitude,
            max_latitude) in decimal degrees.
        :rtype: tuple

        :raises ValueError: When Nominatim returns no match for the area.
        :raises RuntimeError: When the geocoding request itself fails.
        """
        request_headers = {"User-Agent": nominatim_user_agent}
        request_parameters = {"q": area_name, "format": "json", "limit": 1}
        try:
            geocode_response = requests.get(
                nominatim_search_url,
                headers=request_headers,
                params=request_parameters,
                timeout=geocode_timeout_seconds)
            geocode_response.raise_for_status()
        except requests.RequestException as geocode_error:
            raise RuntimeError(
                "Could not reach the OpenStreetMap geocoder to resolve the "
                "area name: " + str(geocode_error))

        geocode_results = geocode_response.json()
        if not geocode_results:
            raise ValueError(
                "No location matched the area name \"" + area_name + "\". Try a "
                "more specific or differently spelled name.")

        # Nominatim boundingbox is [south, north, west, east] as strings.
        south_latitude, north_latitude, west_longitude, east_longitude = (
            geocode_results[0]["boundingbox"])
        return (
            float(west_longitude),
            float(south_latitude),
            float(east_longitude),
            float(north_latitude))

    def build_bounding_box_polygon(self, bounding_box):
        """Build a closed GeoJSON polygon ring from a bounding box tuple.

        :param bounding_box: A (min_longitude, min_latitude, max_longitude,
            max_latitude) tuple.
        :type bounding_box: tuple

        :returns: A GeoJSON Polygon geometry dictionary.
        :rtype: dict
        """
        min_longitude, min_latitude, max_longitude, max_latitude = bounding_box
        return {
            "type": "Polygon",
            "coordinates": [[
                [min_longitude, min_latitude],
                [max_longitude, min_latitude],
                [max_longitude, max_latitude],
                [min_longitude, max_latitude],
                [min_longitude, min_latitude],
            ]],
        }

    def search_scenes(self, source, area_name, start_date, end_date, cloud_max):
        """Search a source for scenes intersecting an area within a date range.

        :param source: One of the supported source names.
        :type source: str
        :param area_name: The free text area of interest.
        :type area_name: str
        :param start_date: Window start as a YYYY-MM-DD string.
        :type start_date: str
        :param end_date: Window end as a YYYY-MM-DD string.
        :type end_date: str
        :param cloud_max: Maximum acceptable cloud cover percent.
        :type cloud_max: int

        :returns: A list of scene dictionaries with the keys id, date, cloud,
            size_mb, thumbnail, source, and any source specific download keys.
        :rtype: list

        :raises ValueError: When the source name is not recognised.
        """
        bounding_box = self.geocode_area_to_bounding_box(area_name)

        if source in copernicus_collection_for_source:
            return self.search_copernicus(
                source, bounding_box, start_date, end_date, cloud_max)
        if source == landsat_source_name:
            return self.search_landsat(
                bounding_box, start_date, end_date, cloud_max)
        if source == aster_source_name:
            return self.search_aster(bounding_box)

        raise ValueError(
            "Unsupported data source \"" + str(source) + "\". Supported sources "
            "are: " + ", ".join(supported_source_names))

    def download_scene(self, scene, target_dir, progress_callback=None):
        """Download a single scene returned by search_scenes.

        :param scene: A scene dictionary from search_scenes.
        :type scene: dict
        :param target_dir: Directory the downloaded file should be written to.
        :type target_dir: str
        :param progress_callback: Optional callable invoked with an integer
            percent as the download streams.
        :type progress_callback: callable

        :returns: The path to the downloaded file.
        :rtype: str

        :raises ValueError: When the scene source is not recognised.
        """
        if not os.path.exists(target_dir):
            os.makedirs(target_dir)

        scene_source = scene.get("source")
        if scene_source in copernicus_collection_for_source:
            return self.download_copernicus(scene, target_dir, progress_callback)
        if scene_source == landsat_source_name:
            return self.download_landsat(scene, target_dir, progress_callback)
        if scene_source == aster_source_name:
            return self.download_aster(scene, target_dir, progress_callback)

        raise ValueError(
            "Unsupported scene source \"" + str(scene_source) + "\".")

    def stream_download_to_file(
            self, download_url, output_path, request_headers, progress_callback):
        """Stream a download to disk in chunks, reporting percent as it goes.

        :param download_url: The URL to download from.
        :type download_url: str
        :param output_path: The file path to write the download to.
        :type output_path: str
        :param request_headers: Headers to send, including any auth token.
        :type request_headers: dict
        :param progress_callback: Optional callable invoked with an integer
            percent, or with -1 when the total size is unknown.
        :type progress_callback: callable

        :returns: The output path that was written.
        :rtype: str

        :raises RuntimeError: When the download request fails.
        """
        try:
            download_response = requests.get(
                download_url,
                headers=request_headers,
                stream=True,
                timeout=search_timeout_seconds)
            download_response.raise_for_status()
        except requests.RequestException as download_error:
            raise RuntimeError("Download failed: " + str(download_error))

        total_bytes = int(download_response.headers.get("Content-Length", 0))
        downloaded_bytes = 0
        with open(output_path, "wb") as output_file:
            for data_chunk in download_response.iter_content(download_chunk_bytes):
                if not data_chunk:
                    continue
                output_file.write(data_chunk)
                downloaded_bytes = downloaded_bytes + len(data_chunk)
                if progress_callback is not None:
                    if total_bytes > 0:
                        progress_callback(int(downloaded_bytes * 100 / total_bytes))
                    else:
                        progress_callback(-1)
        return output_path

    def search_copernicus(
            self, source, bounding_box, start_date, end_date, cloud_max):
        """Search the Copernicus Data Space STAC API for Sentinel products.

        :param source: Either the Sentinel-1 or Sentinel-2 source name.
        :type source: str
        :param bounding_box: The (min_longitude, min_latitude, max_longitude,
            max_latitude) tuple to search within.
        :type bounding_box: tuple
        :param start_date: Window start as a YYYY-MM-DD string.
        :type start_date: str
        :param end_date: Window end as a YYYY-MM-DD string.
        :type end_date: str
        :param cloud_max: Maximum acceptable cloud cover percent. Applied to
            Sentinel-2 only; Sentinel-1 is radar and carries no cloud cover.
        :type cloud_max: int

        :returns: A list of scene dictionaries.
        :rtype: list

        :raises RuntimeError: When the STAC search request fails.
        """
        collection_name = copernicus_collection_for_source[source]
        search_body = {
            "collections": [collection_name],
            "intersects": self.build_bounding_box_polygon(bounding_box),
            "datetime": start_date + "T00:00:00Z/" + end_date + "T23:59:59Z",
            "limit": 50,
        }
        if source == sentinel_2_source_name:
            search_body["query"] = {"eo:cloud_cover": {"lte": cloud_max}}

        try:
            stac_response = requests.post(
                copernicus_stac_search_url,
                json=search_body,
                timeout=search_timeout_seconds)
            stac_response.raise_for_status()
        except requests.RequestException as search_error:
            raise RuntimeError(
                "Copernicus scene search failed: " + str(search_error))

        found_scenes = []
        for stac_feature in stac_response.json().get("features", []):
            feature_properties = stac_feature.get("properties", {})
            thumbnail_url = ""
            for asset_name, asset_value in stac_feature.get("assets", {}).items():
                if asset_name.lower() in ("thumbnail", "quicklook"):
                    thumbnail_url = asset_value.get("href", "")
                    break
            found_scenes.append({
                "source": source,
                "id": stac_feature.get("id", ""),
                "product_id": stac_feature.get("id", ""),
                "date": str(feature_properties.get("datetime", ""))[:10],
                "cloud": feature_properties.get("eo:cloud_cover"),
                "size_mb": None,
                "thumbnail": thumbnail_url,
            })
        return found_scenes

    def get_copernicus_access_token(self):
        """Obtain an OData access token from the Data Space identity service.

        :returns: A bearer access token string.
        :rtype: str

        :raises ValueError: When Copernicus credentials are not configured.
        :raises RuntimeError: When the token request fails for other reasons.
        """
        copernicus_username = self.settings_manager.get_copernicus_username()
        copernicus_password = self.settings_manager.get_copernicus_password()
        if not copernicus_username or not copernicus_password:
            raise ValueError(
                "Copernicus credentials are not set. Add your Copernicus Data "
                "Space username and password in Settings.")

        token_request_body = {
            "client_id": copernicus_token_client_id,
            "grant_type": "password",
            "username": copernicus_username,
            "password": copernicus_password,
        }
        try:
            token_response = requests.post(
                copernicus_token_url,
                data=token_request_body,
                timeout=token_timeout_seconds)
        except requests.RequestException as token_error:
            raise RuntimeError(
                "Could not reach the Copernicus identity service: "
                + str(token_error))

        if token_response.status_code == 401:
            raise ValueError(
                "Copernicus authentication failed. Check your Copernicus "
                "credentials in Settings.")
        try:
            token_response.raise_for_status()
        except requests.HTTPError as token_http_error:
            raise RuntimeError(
                "Copernicus token request failed: " + str(token_http_error))

        access_token = token_response.json().get("access_token", "")
        if not access_token:
            raise RuntimeError(
                "Copernicus identity service returned no access token.")
        return access_token

    def download_copernicus(self, scene, target_dir, progress_callback):
        """Download a Sentinel product zip from the OData endpoint.

        :param scene: A Copernicus scene dictionary from search_copernicus.
        :type scene: dict
        :param target_dir: Directory to write the product zip to.
        :type target_dir: str
        :param progress_callback: Optional percent reporting callable.
        :type progress_callback: callable

        :returns: The path to the downloaded product zip.
        :rtype: str
        """
        access_token = self.get_copernicus_access_token()
        product_id = scene["product_id"]
        download_url = copernicus_odata_download_url.format(product_id=product_id)
        request_headers = {"Authorization": "Bearer " + access_token}

        scene_name = scene.get("id") or product_id
        output_path = os.path.join(target_dir, scene_name + ".zip")
        return self.stream_download_to_file(
            download_url, output_path, request_headers, progress_callback)

    def build_landsat_api(self):
        """Authenticate against USGS Earth Explorer and return a search api.

        :returns: An authenticated landsatxplore API instance.
        :rtype: landsatxplore.api.API

        :raises ImportError: When landsatxplore is not installed.
        :raises ValueError: When USGS credentials are not set or are rejected.
        """
        require_landsatxplore()
        from landsatxplore.api import API
        from landsatxplore.errors import EarthExplorerError

        usgs_username = self.settings_manager.get_usgs_username()
        usgs_password = self.settings_manager.get_usgs_password()
        if not usgs_username or not usgs_password:
            raise ValueError(
                "USGS credentials are not set. Add your USGS Earth Explorer "
                "username and password in Settings.")

        try:
            return API(usgs_username, usgs_password)
        except EarthExplorerError:
            raise ValueError(
                "USGS authentication failed. Check your USGS credentials in "
                "Settings.")

    def search_landsat(self, bounding_box, start_date, end_date, cloud_max):
        """Search USGS Earth Explorer for Landsat 8 and 9 Collection 2 scenes.

        :param bounding_box: The (min_longitude, min_latitude, max_longitude,
            max_latitude) tuple to search within.
        :type bounding_box: tuple
        :param start_date: Window start as a YYYY-MM-DD string.
        :type start_date: str
        :param end_date: Window end as a YYYY-MM-DD string.
        :type end_date: str
        :param cloud_max: Maximum acceptable cloud cover percent.
        :type cloud_max: int

        :returns: A list of scene dictionaries.
        :rtype: list

        :raises RuntimeError: When the scene search itself fails.
        """
        min_longitude, min_latitude, max_longitude, max_latitude = bounding_box
        landsat_api = self.build_landsat_api()
        try:
            search_results = landsat_api.search(
                dataset="landsat_ot_c2_l2",
                bbox=(min_longitude, min_latitude, max_longitude, max_latitude),
                start_date=start_date,
                end_date=end_date,
                max_cloud_cover=cloud_max)
        except Exception as search_error:
            raise RuntimeError("Landsat scene search failed: " + str(search_error))
        finally:
            landsat_api.logout()

        found_scenes = []
        for search_result in search_results:
            found_scenes.append({
                "source": landsat_source_name,
                "id": search_result.get("display_id", search_result.get("entity_id", "")),
                "entity_id": search_result.get("entity_id", ""),
                "dataset": "landsat_ot_c2_l2",
                "date": str(search_result.get("acquisition_date", ""))[:10],
                "cloud": search_result.get("cloud_cover"),
                "size_mb": None,
                "thumbnail": search_result.get("browse_url", ""),
            })
        return found_scenes

    def download_landsat(self, scene, target_dir, progress_callback):
        """Download a Landsat scene through landsatxplore EarthExplorer.

        landsatxplore writes the product tar to the target directory itself and
        does not expose byte level progress, so the callback is pulsed at start
        and completion with an indeterminate marker.

        :param scene: A Landsat scene dictionary from search_landsat.
        :type scene: dict
        :param target_dir: Directory to write the product to.
        :type target_dir: str
        :param progress_callback: Optional percent reporting callable.
        :type progress_callback: callable

        :returns: The path to the downloaded product.
        :rtype: str

        :raises ValueError: When USGS credentials are not set or are rejected.
        :raises RuntimeError: When the download itself fails.
        """
        require_landsatxplore()
        from landsatxplore.earthexplorer import EarthExplorer
        from landsatxplore.errors import EarthExplorerError

        usgs_username = self.settings_manager.get_usgs_username()
        usgs_password = self.settings_manager.get_usgs_password()
        if not usgs_username or not usgs_password:
            raise ValueError(
                "USGS credentials are not set. Add your USGS Earth Explorer "
                "username and password in Settings.")

        try:
            earth_explorer = EarthExplorer(usgs_username, usgs_password)
        except EarthExplorerError:
            raise ValueError(
                "USGS authentication failed. Check your USGS credentials in "
                "Settings.")

        if progress_callback is not None:
            progress_callback(-1)
        try:
            downloaded_path = earth_explorer.download(
                scene["entity_id"], output_dir=target_dir)
        except Exception as download_error:
            raise RuntimeError("Landsat download failed: " + str(download_error))
        finally:
            earth_explorer.logout()

        if progress_callback is not None:
            progress_callback(100)
        return downloaded_path

    def search_aster(self, bounding_box):
        """Search the NASA Earthdata CMR API for ASTER GDEM granules.

        :param bounding_box: The (min_longitude, min_latitude, max_longitude,
            max_latitude) tuple to search within.
        :type bounding_box: tuple

        :returns: A list of scene dictionaries.
        :rtype: list

        :raises RuntimeError: When the CMR search request fails.
        """
        min_longitude, min_latitude, max_longitude, max_latitude = bounding_box
        request_parameters = {
            "short_name": aster_gdem_short_name,
            "bounding_box": ",".join(str(coordinate) for coordinate in (
                min_longitude, min_latitude, max_longitude, max_latitude)),
            "page_size": 50,
        }
        try:
            cmr_response = requests.get(
                cmr_granule_search_url,
                params=request_parameters,
                timeout=search_timeout_seconds)
            cmr_response.raise_for_status()
        except requests.RequestException as search_error:
            raise RuntimeError("ASTER granule search failed: " + str(search_error))

        found_scenes = []
        for cmr_entry in cmr_response.json().get("feed", {}).get("entry", []):
            download_url = ""
            for entry_link in cmr_entry.get("links", []):
                link_relation = entry_link.get("rel", "")
                if link_relation.endswith("/data#") and "href" in entry_link:
                    download_url = entry_link["href"]
                    break
            found_scenes.append({
                "source": aster_source_name,
                "id": cmr_entry.get("title", cmr_entry.get("id", "")),
                "download_url": download_url,
                "date": str(cmr_entry.get("time_start", ""))[:10],
                "cloud": None,
                "size_mb": self.parse_optional_float(cmr_entry.get("granule_size")),
                "thumbnail": "",
            })
        return found_scenes

    def download_aster(self, scene, target_dir, progress_callback):
        """Download an ASTER GDEM granule from its Earthdata data link.

        Earthdata data links redirect through URS authentication, so the stored
        USGS or Earthdata credentials are supplied through HTTP basic auth on a
        session that follows the redirect chain.

        :param scene: An ASTER scene dictionary from search_aster.
        :type scene: dict
        :param target_dir: Directory to write the granule to.
        :type target_dir: str
        :param progress_callback: Optional percent reporting callable.
        :type progress_callback: callable

        :returns: The path to the downloaded granule.
        :rtype: str

        :raises ValueError: When Earthdata credentials are not set.
        :raises RuntimeError: When the download itself fails.
        """
        download_url = scene.get("download_url", "")
        if not download_url:
            raise RuntimeError(
                "This ASTER granule has no downloadable data link.")

        earthdata_username = self.settings_manager.get_usgs_username()
        earthdata_password = self.settings_manager.get_usgs_password()
        if not earthdata_username or not earthdata_password:
            raise ValueError(
                "Earthdata credentials are not set. ASTER downloads need a NASA "
                "Earthdata login; add it as your USGS username and password in "
                "Settings.")

        granule_name = os.path.basename(download_url.split("?")[0])
        if not granule_name:
            granule_name = scene.get("id", "aster_granule") + ".zip"
        output_path = os.path.join(target_dir, granule_name)

        download_session = requests.Session()
        download_session.auth = (earthdata_username, earthdata_password)
        try:
            download_response = download_session.get(
                download_url, stream=True, timeout=search_timeout_seconds)
            if download_response.status_code in (401, 403):
                raise ValueError(
                    "Earthdata authentication failed. Check your Earthdata "
                    "credentials in Settings and confirm you accepted the LP "
                    "DAAC data agreement.")
            download_response.raise_for_status()
        except requests.RequestException as download_error:
            raise RuntimeError("ASTER download failed: " + str(download_error))

        total_bytes = int(download_response.headers.get("Content-Length", 0))
        downloaded_bytes = 0
        with open(output_path, "wb") as output_file:
            for data_chunk in download_response.iter_content(download_chunk_bytes):
                if not data_chunk:
                    continue
                output_file.write(data_chunk)
                downloaded_bytes = downloaded_bytes + len(data_chunk)
                if progress_callback is not None:
                    if total_bytes > 0:
                        progress_callback(int(downloaded_bytes * 100 / total_bytes))
                    else:
                        progress_callback(-1)
        return output_path

    def parse_optional_float(self, raw_value):
        """Parse a value to a float, returning None when it cannot be parsed.

        :param raw_value: The value to parse, possibly None or a string.
        :type raw_value: object

        :returns: The parsed float, or None.
        :rtype: float
        """
        if raw_value is None:
            return None
        try:
            return float(raw_value)
        except (TypeError, ValueError):
            return None


class SceneSearchWorker(QThread):
    """Run SatFetcher.search_scenes on a background thread.

    The QGIS main thread stays responsive while the geocoding and search
    network round trips happen. Results arrive through the finished signal and
    any failure through the error signal so the Fetch tab can surface it in the
    Log tab.
    """

    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(
            self, sat_fetcher, source, area_name, start_date, end_date,
            cloud_max, parent=None):
        """Construct the search worker.

        :param sat_fetcher: The SatFetcher to drive the search through.
        :type sat_fetcher: SatFetcher
        :param source: One of the supported source names.
        :type source: str
        :param area_name: The free text area of interest.
        :type area_name: str
        :param start_date: Window start as a YYYY-MM-DD string.
        :type start_date: str
        :param end_date: Window end as a YYYY-MM-DD string.
        :type end_date: str
        :param cloud_max: Maximum acceptable cloud cover percent.
        :type cloud_max: int
        """
        super(SceneSearchWorker, self).__init__(parent)
        self.sat_fetcher = sat_fetcher
        self.source = source
        self.area_name = area_name
        self.start_date = start_date
        self.end_date = end_date
        self.cloud_max = cloud_max

    def run(self):
        """Search for scenes and emit either finished or error."""
        try:
            found_scenes = self.sat_fetcher.search_scenes(
                self.source,
                self.area_name,
                self.start_date,
                self.end_date,
                self.cloud_max)
            self.finished.emit(found_scenes)
        except Exception as search_error:
            self.error.emit(str(search_error))


class SceneDownloadWorker(QThread):
    """Download a list of scenes on a background thread, reporting progress.

    Scenes are downloaded one at a time. The scene_progress signal carries the
    zero based scene index and a percent for that scene; a percent of minus one
    means the source does not report byte level progress. The scene_finished
    signal carries the scene index and the written file path as each download
    completes. The scene_failed signal carries the scene index and an error
    string when a single scene fails, after which the worker moves on to the
    next scene. The all_finished signal fires once every scene has been
    attempted.
    """

    scene_progress = pyqtSignal(int, int)
    scene_finished = pyqtSignal(int, str)
    scene_failed = pyqtSignal(int, str)
    all_finished = pyqtSignal()

    def __init__(self, sat_fetcher, scenes, target_dir, parent=None):
        """Construct the download worker.

        :param sat_fetcher: The SatFetcher to drive downloads through.
        :type sat_fetcher: SatFetcher
        :param scenes: The list of scene dictionaries to download.
        :type scenes: list
        :param target_dir: Directory the downloads should be written to.
        :type target_dir: str
        """
        super(SceneDownloadWorker, self).__init__(parent)
        self.sat_fetcher = sat_fetcher
        self.scenes = scenes
        self.target_dir = target_dir

    def run(self):
        """Download each scene in turn, emitting per scene progress signals."""
        for scene_index, scene in enumerate(self.scenes):
            try:
                downloaded_path = self.sat_fetcher.download_scene(
                    scene,
                    self.target_dir,
                    progress_callback=lambda percent, index=scene_index:
                        self.scene_progress.emit(index, percent))
                self.scene_finished.emit(scene_index, downloaded_path)
            except Exception as download_error:
                self.scene_failed.emit(scene_index, str(download_error))
        self.all_finished.emit()
