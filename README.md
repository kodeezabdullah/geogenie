# GeoGenie

GeoGenie is an AI-powered GIS automation plugin for QGIS. You describe a task
in plain English in a chat panel, and GeoGenie turns it into a complete
workflow: it downloads satellite imagery, fetches OpenStreetMap data, runs the
analysis you asked for, saves a reusable standalone PyQGIS pipeline to your
drive, and exports a publication-ready map.

The whole experience is conversational. One chat produces one plan and one run.
GeoGenie proposes a plan, you approve it, and it executes — downloading data,
computing the result, building the layout, and reporting progress as it goes.
The pipeline it writes is plain Python you can read, re-run, edit, or schedule
without GeoGenie or even QGIS in the loop. Nothing runs in the background and no
network call happens without you asking for it.

<!-- SCREENSHOT: GeoGenie chat panel showing a plan approval card. Add docs/screenshot-chat.png and uncomment: -->
<!-- ![GeoGenie chat panel with a plan approval card](docs/screenshot-chat.png) -->

## What GeoGenie does

- A chat-first interface inside a QGIS dock panel. You type a request, GeoGenie
  asks any clarifying questions, then shows an approval card with the exact plan
  before anything runs.
- Scoped chats on the Fetch, Analyze, and Pipeline tabs for driving each step
  conversationally, with the manual controls always one click away.
- Automatic satellite download: Sentinel-1 and Sentinel-2 from the Copernicus
  Data Space, Landsat from USGS EarthExplorer, and ASTER from NASA Earthdata.
- OpenStreetMap data pull (buildings, roads, water, boundaries).
- Spatial analysis: NDVI and NDWI from satellite bands, and basic SAR flood
  detection from a before/after Sentinel-1 pair.
- Reusable pipeline generation: every run is saved as a self-contained Python
  script plus a context file, so you can reproduce or adapt it later.
- AI or manual map layouts (title, legend, scale bar, north arrow) exported to
  PDF and PNG.
- A generated standalone scheduler script for unattended, repeated runs.

## Key features

- **Plain-English workflows.** Describe the task; GeoGenie plans it and shows
  you the plan before running.
- **Free AI models.** The plugin uses your own free OpenRouter API key and runs
  every request on a chain of free models, falling back automatically if one is
  unavailable. AI usage costs nothing. Model selection is invisible — you never
  pick or see model names.
- **Standalone pipelines.** Generated scripts depend only on the standard
  library, `requests`, GDAL (which ships with QGIS), and NumPy, with optional
  libraries behind import guards. They import nothing from the plugin itself.
- **No surprises.** No automatic installs, no background services, no silent
  network calls, no startup popups. Every action is something you triggered.
- **Credentials stay in QSettings.** Account credentials are stored under the
  QGIS settings namespace, never written into generated scripts or context
  files.

## Requirements

- **QGIS 3.28 or newer** (the plugin uses the Qt6-style scoped-enum and
  `exec()` API surface that QGIS guarantees from 3.28 onward; it also runs on
  QGIS 4.x).
- **An OpenRouter API key** for the AI features. It is free — create one at
  [https://openrouter.ai](https://openrouter.ai). This is the single AI setting
  the plugin needs, and every request uses free models, so it costs nothing.
- **Optional accounts** for satellite download, both free:
  - Copernicus Data Space, for Sentinel-1 and Sentinel-2 —
    [https://dataspace.copernicus.eu](https://dataspace.copernicus.eu)
  - USGS EarthExplorer, for Landsat —
    [https://ers.cr.usgs.gov/register](https://ers.cr.usgs.gov/register)
- **Optional Python libraries.** The plugin always loads without them; only the
  features that need a missing library are disabled until you install it.
  GeoGenie never installs anything for you. Install them yourself with:

  ```
  python -m pip install sentinelsat osmnx rasterio geopandas pyroSAR scikit-learn APScheduler
  ```

  | Library | Feature it enables |
  | --- | --- |
  | sentinelsat | Sentinel imagery fetch |
  | osmnx | OpenStreetMap data pull |
  | rasterio | Reading and writing raster imagery |
  | geopandas | Vector clipping and geometry |
  | pyroSAR | SAR flood detection |
  | scikit-learn | Land cover classification |
  | APScheduler | Scheduler scripts |

  Use the Python environment that QGIS runs on (the OSGeo4W shell on Windows, or
  your system Python on Linux/macOS) so the libraries are visible to the plugin.
  GeoGenie's onboarding and Settings both include a dependency check that lists
  exactly what is missing with a copy-paste install command.

## Installation

### From the QGIS Plugin Manager (once published)

1. In QGIS, open **Plugins > Manage and Install Plugins**.
2. Search for **GeoGenie**.
3. Click **Install Plugin**.

### From a ZIP

1. Download `geogenie.zip` from the
   [releases page](https://github.com/kodeezabdullah/geogenie/releases).
2. In QGIS, open **Plugins > Manage and Install Plugins > Install from ZIP**.
3. Select the downloaded `geogenie.zip` and click **Install Plugin**.

After installation, a GeoGenie icon appears on the toolbar. Click it to open the
dock panel.

## Quick start

The first time you open GeoGenie, a short scripted onboarding runs entirely in
the chat with no network calls:

1. **Add your OpenRouter API key.** This step is required — the AI features
   cannot run without it. There is a "Why do I need this?" note explaining that
   the key is yours, free, and used only with free models.
2. **Add Copernicus / USGS accounts, or skip.** Add them now for satellite
   download, or skip and add them later in Settings.
3. **Confirm your save paths** for pipelines and outputs.
4. **Run an optional dependency check.** Skip is always available, so this never
   blocks you.

Once onboarded, just describe what you want. For example:

> Download a recent cloud-free Sentinel-2 image of Lahore, compute NDVI, and
> export a map.

GeoGenie asks anything it needs to, shows an approval card with the plan, and on
approval downloads the imagery, computes NDVI, builds the layout, and reports
progress to the chat and the Log tab. The generated pipeline is saved to your
pipeline folder for re-running later.

<!-- SCREENSHOT: NDVI result map exported by a generated pipeline. Add docs/screenshot-result.png and uncomment: -->
<!-- ![NDVI result map exported by a generated pipeline](docs/screenshot-result.png) -->

## How generated pipelines and the scheduler work

Every approved run is written as a **standalone Python script** plus a context
file in your pipeline folder. The script is fully self-contained: it imports
only the standard library, `requests`, GDAL, and NumPy as hard requirements,
with optional libraries (`osmnx`, `landsatxplore`) behind import guards that
print the pip command if they are missing. It imports nothing from the plugin,
so you can run it directly with the QGIS Python interpreter, independently of
GeoGenie.

Each script starts with a health check (paths exist, enough free disk space,
internet reachable), then downloads, loads, clips, and analyzes, emitting
progress markers as it goes.

**Credentials are passed by environment variables**, never embedded by the
plugin. The script reads:

- `GEOGENIE_COPERNICUS_USER` and `GEOGENIE_COPERNICUS_PASSWORD`
- `GEOGENIE_USGS_USER` and `GEOGENIE_USGS_PASSWORD`

If you prefer convenience over secrecy, the script also has clearly-marked
empty `EMBEDDED_` constants you may paste credentials into yourself — the
plugin always generates these empty and explains the plain-text trade-off in a
comment. No credential value from your settings is ever written into a
generated script, context file, or scheduler script.

For repeated runs, the Pipeline tab generates a **standalone scheduler script**
that you register with Windows Task Scheduler or cron. GeoGenie itself never
runs anything in the background; scheduling is entirely under your control
through your operating system's scheduler.

## Limitations

GeoGenie is honest about its scope:

- **No heavy InSAR or SNAP processing.** GeoGenie does not perform
  interferometric SAR, coherence, or any SNAP-based processing.
- **Basic SAR flood detection only.** Flood detection is a straightforward
  backscatter-difference threshold on a before/after Sentinel-1 GRD pair, not a
  calibrated hydrological product.
- **No background scheduling inside QGIS.** Scheduling is done with a generated
  standalone script and your OS scheduler. The plugin runs nothing on its own.
- **One run at a time.** A single conversation produces a single plan and a
  single run; this is not a multi-step autonomous agent loop.
- **Satellite download depends on third-party services** (Copernicus Data
  Space, USGS, NASA Earthdata) and their free accounts and availability.

## License

GeoGenie is released under the **GNU General Public License v2 or any later
version**. See the [LICENSE](LICENSE) file for the full text.

## Author and links

- Author: kodeezabdullah
- Repository: [https://github.com/kodeezabdullah/geogenie](https://github.com/kodeezabdullah/geogenie)
- Issue tracker: [https://github.com/kodeezabdullah/geogenie/issues](https://github.com/kodeezabdullah/geogenie/issues)
