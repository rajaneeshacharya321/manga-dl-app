@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "PY=python"
set "APKSRC=%~dp0android\app\build\outputs\apk\release\app-release.apk"

echo === Publish an update for the in-app updater ===
set /p VER=New version (for example 1.1.0): 
if "%VER%"=="" goto :fail
set /p NOTES=What changed (one line): 

set "APKARG="
if exist "%APKSRC%" (
  set /p WITHAPK=Include the Android APK too? [y/N]: 
  if /i "!WITHAPK!"=="y" set "APKARG=--apk "%APKSRC%""
)

echo.
echo === Building the release files ===
"%PY%" make_release.py %VER% "%NOTES%" %APKARG%
if errorlevel 1 goto :fail

set "FILES=dist\release\manga_dl_update.zip dist\release\version.json"
if exist "dist\release\manga_dl.apk" set "FILES=!FILES! dist\release\manga_dl.apk"

echo.
where gh >nul 2>nul
if errorlevel 1 (
  echo GitHub CLI ^(gh^) not found, so upload by hand:
  echo   1. Create a release tagged v%VER%
  echo   2. Attach every file in dist\release
  explorer "%~dp0dist\release"
  start "" "https://github.com/rajaneeshacharya321/manga-dl-app/releases/new?tag=v%VER%"
  goto :finish
)

echo === Uploading to GitHub as v%VER% ===
gh release create v%VER% %FILES% --title "v%VER%" --notes "%NOTES%"
if errorlevel 1 (
  echo Upload failed. Run "gh auth login" once, or upload dist\release by hand.
  explorer "%~dp0dist\release"
  goto :fail
)
echo Released v%VER%. Installed apps pick it up on their next check.

:finish
echo.
pause
exit /b 0

:fail
echo.
echo Release not published.
pause
exit /b 1
