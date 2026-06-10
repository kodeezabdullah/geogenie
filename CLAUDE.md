# GeoGenie — QGIS Plugin
AI-powered GIS automation: plain English task -> AI plan -> satellite download -> analysis -> reusable PyQGIS pipeline -> map export. Version 1.0.0, GPL v2+, author kodeezabdullah, qgisMinimumVersion 3.16.

## Architecture (V1)
- 1 toolbar icon -> 1 dock panel -> 5 tabs: AI, Fetch, Analyze, Pipeline, Log. Settings dialog via gear button top-right of dock.
- Folder structure: root has __init__.py, geogenie.py, metadata.txt, icon.png, requirements.txt. core/ has ai_core.py, pipeline_manager.py, settings_manager.py. modules/ has sat_fetch.py, osm_pull.py, analyzer.py, sar_flood.py. ui/ has dock_panel.py, settings_dialog.py, approval_card.py, pipeline_viewer.py, layout_chooser.py.
- Build on top of the existing Plugin Builder scaffold in geogenie/, refactor it, do not regenerate.

## Hard Constraints (QGIS plugin policy)
- No auto pip installs. Startup dependency checker shows non-blocking dialog with copy-paste pip commands. Plugin still loads; only affected features disabled. Required libs: sentinelsat, osmnx, rasterio, geopandas, pyroSAR, scikit-learn, APScheduler.
- No background services. Scheduler = generated standalone script user runs via Windows Task Scheduler or cron.
- No silent network calls. All processing user-triggered.
- Credentials only via QSettings under "geogenie/" namespace, never plain text files.
- No hardcoded dates: end_date = datetime.now() - timedelta(days=offset_days), start_date = end_date - timedelta(days=time_intent_days).
- Context JSON uses relative paths; base_dir stored separately.
- GDAL for heavy raster ops (ships with QGIS): gdal_calc for band math, gdalwarp for clip/reproject.
- Copernicus endpoint: https://catalogue.dataspace.copernicus.eu (old SciHub is dead).
- Log tab append-only, timestamped, user clears manually. Every error caught and shown in Log.

## QSettings keys ("geogenie/" prefix)
ai_mode (free | own_key), openrouter_api_key, primary_model, copernicus_username, copernicus_password, usgs_username, usgs_password, pipeline_save_path (default D:/GIS_Pipelines/), output_save_path (default D:/GIS_Outputs/)

## Free model fallback chain (OpenRouter, in order)
google/gemma-4-31b-it:free, nvidia/nemotron-3-super-120b-a12b:free, openai/gpt-oss-120b:free, qwen/qwen3-coder:free, moonshotai/kimi-k2.6:free, google/gemma-4-26b-a4b-it:free, nvidia/nemotron-3-nano-30b-a3b:free, qwen/qwen3-next-80b-a3b-instruct:free, meta-llama/llama-3.3-70b-instruct:free, openai/gpt-oss-20b:free

## Phases
- [x] Phase 1 (DONE): plugin skeleton, metadata.txt, settings_manager.py, settings_dialog.py, 5-tab dock skeleton, dependency checker, toolbar icon
- [x] Phase 2 (DONE): ai_core.py, fallback chain, intent parsing to JSON, approval card UI
- [x] Phase 3 (DONE): pipeline_manager.py, context JSON writer, code preview, subprocess execution, pipeline library tab, scheduler script generator
- [x] Phase 4 (DONE): sat_fetch.py (Sentinel via Data Space STAC search + OData token download since sentinelsat cannot reach Data Space, Landsat via landsatxplore, ASTER via Earthdata CMR), scene search UI, osm_pull.py, auto-load layers
- [x] Phase 5 (DONE): analyzer.py (product extraction, NDVI/NDWI via the GDAL Python API + numpy, stats, classify, color ramps), sar_flood.py (pyroSAR identify + SNAP-free GRD export, dB conversion, flood mask), AI threshold suggestion in ai_core.py, Analyze tab classification approval flow, real NDVI/NDWI block in generated pipelines
- [x] Phase 6 (DONE): ui/layout_chooser.py (LayoutChooser dialog, LayoutPreviewDialog with Looks Good/Regenerate, ManualLayoutSetup with instruction label + QFileSystemWatcher on templates/), core/layout_generator.py (QgsPrintLayout builder: map, title, dynamic date expression, legend, scale bar, north arrow via QgsApplication.svgPaths with "N" label fallback, attribution, .qpt save via QgsReadWriteContext, PNG thumbnail rendering, orientation/title variation on Regenerate), template reuse check in the approval flow, real .qpt-based PDF/PNG export embedded in generated pipelines, Edit Layout button per Pipeline tab row
- [ ] Phase 7: progress bar, live log updates, result summary card
- [ ] Phase 8: error handling sweep, icon.png, README, clean ZIP, publish

## Deployment
Every phase must end by running deploy.ps1 (at the repo root), which copies the geogenie/ plugin folder into %APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\geogenie, excluding __pycache__ and .git. Run with: powershell -ExecutionPolicy Bypass -File deploy.ps1

## Style
No Co-authored-by or AI attribution in commits. No emojis in commits or README. Full descriptive variable names. No unary operators. Avoid helper functions where avoidable.
