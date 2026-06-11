# package.ps1 — build a clean geogenie.zip for the QGIS Plugin Repository.
# Run at the repo root:
#   powershell -ExecutionPolicy Bypass -File package.ps1
#
# The QGIS repository requires the archive to contain a single top-level folder
# named after the plugin (geogenie/), so the zip is built from a staging copy
# that preserves that structure. Build caches, VCS data, editor/agent state,
# and test artifacts are excluded.

$ErrorActionPreference = "Stop"

$sourcePluginDirectory = Join-Path $PSScriptRoot "geogenie"
$outputZipPath = Join-Path $PSScriptRoot "geogenie.zip"
$stagingRootDirectory = Join-Path $PSScriptRoot ".package_staging"
$stagedPluginDirectory = Join-Path $stagingRootDirectory "geogenie"

if (-not (Test-Path $sourcePluginDirectory)) {
    Write-Error "Source plugin folder not found: $sourcePluginDirectory"
    exit 1
}

# Directory names excluded anywhere in the tree. Beyond build caches and VCS
# data, the Plugin Builder scaffold ships a Sphinx help/ tree, a .github/ CI
# folder, and an i18n/ translation stub that are developer tooling, not runtime
# plugin code, so they are left out of the published archive.
$excludedDirectoryNames = @(
    "__pycache__", ".git", ".claude", ".pytest_cache", "test", "tests",
    "help", ".github", "i18n")

# File name patterns excluded anywhere in the tree. This drops compiled Python,
# VCS dotfiles, and the Plugin Builder build-tooling files (Makefile, pb_tool,
# pre-commit, qgis-plugin-ci, and the generated README.html/README.txt) that
# are not needed to run the plugin.
$excludedFilePatterns = @(
    "*.pyc", "*.pyo", ".gitignore", ".gitattributes",
    ".pre-commit-config.yaml", ".qgis-plugin-ci",
    "Makefile", "pb_tool.cfg", "README.html", "README.txt")

if (Test-Path $stagingRootDirectory) {
    Remove-Item -Recurse -Force $stagingRootDirectory
}
New-Item -ItemType Directory -Force -Path $stagedPluginDirectory | Out-Null

Get-ChildItem -Path $sourcePluginDirectory -Recurse | Where-Object {
    $relativePath = $_.FullName.Substring($sourcePluginDirectory.Length).TrimStart('\')
    $pathSegments = $relativePath -split '\\'
    $isExcluded = $false
    foreach ($segment in $pathSegments) {
        if ($excludedDirectoryNames -contains $segment) {
            $isExcluded = $true
            break
        }
    }
    if (-not $isExcluded -and -not $_.PSIsContainer) {
        foreach ($pattern in $excludedFilePatterns) {
            if ($_.Name -like $pattern) {
                $isExcluded = $true
                break
            }
        }
    }
    -not $isExcluded
} | ForEach-Object {
    $relativePath = $_.FullName.Substring($sourcePluginDirectory.Length).TrimStart('\')
    $targetPath = Join-Path $stagedPluginDirectory $relativePath
    if ($_.PSIsContainer) {
        New-Item -ItemType Directory -Force -Path $targetPath | Out-Null
    }
    else {
        $targetParent = Split-Path $targetPath -Parent
        if (-not (Test-Path $targetParent)) {
            New-Item -ItemType Directory -Force -Path $targetParent | Out-Null
        }
        Copy-Item -Path $_.FullName -Destination $targetPath -Force
    }
}

if (Test-Path $outputZipPath) {
    Remove-Item -Force $outputZipPath
}

# Compress the staged geogenie folder so the archive has a single top-level
# geogenie/ entry, exactly as the QGIS repository expects.
Compress-Archive -Path $stagedPluginDirectory -DestinationPath $outputZipPath -Force

Remove-Item -Recurse -Force $stagingRootDirectory

Write-Host "Built: $outputZipPath"
Write-Host ""
Write-Host "Archive contents:"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($outputZipPath)
try {
    $archive.Entries | ForEach-Object { Write-Host "  $($_.FullName)" }
}
finally {
    $archive.Dispose()
}
