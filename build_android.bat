@echo off
setlocal
cd /d "%~dp0"

echo === 1/3  Syncing web + Python files into the Android project ===
python android\sync.py
if errorlevel 1 goto :fail

echo.
echo === 2/3  Building the release APK (first run can take several minutes) ===
if not defined ANDROID_HOME set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"
if not defined ANDROID_SDK_ROOT set "ANDROID_SDK_ROOT=%ANDROID_HOME%"

set "GRADLE_BAT="
rem AGP 8.5.2 + Chaquopy 16 need Gradle 8.x (Gradle 9 breaks them), so prefer 8.7.
if exist "%USERPROFILE%\.gradle\dist87\gradle-8.7\bin\gradle.bat" set "GRADLE_BAT=%USERPROFILE%\.gradle\dist87\gradle-8.7\bin\gradle.bat"
if not defined GRADLE_BAT if exist "%USERPROFILE%\Downloads\gradle-dist\gradle-8.7\bin\gradle.bat" set "GRADLE_BAT=%USERPROFILE%\Downloads\gradle-dist\gradle-8.7\bin\gradle.bat"
if not defined GRADLE_BAT if exist "android\gradlew.bat" set "GRADLE_BAT=%~dp0android\gradlew.bat"
if not defined GRADLE_BAT (
  for /d %%A in ("%USERPROFILE%\.gradle\wrapper\dists\gradle-*-bin") do (
    for /d %%B in ("%%A\*") do (
      for /d %%C in ("%%B\gradle-*") do (
        if exist "%%C\bin\gradle.bat" set "GRADLE_BAT=%%C\bin\gradle.bat"
      )
    )
  )
)
if not defined GRADLE_BAT (
  where gradle >nul 2>nul && set "GRADLE_BAT=gradle"
)
if not defined GRADLE_BAT (
  echo Could not find Gradle. Install it or open the android folder once in Android Studio.
  goto :fail
)

pushd android
rem Every build gets a higher version code so Android treats it as an update (never a downgrade).
set "VERFILE=%~dp0android\version_code.txt"
if not exist "%VERFILE%" echo 16>"%VERFILE%"
set /p VCODE=<"%VERFILE%"
set /a VCODE=%VCODE%+1
echo %VCODE%>"%VERFILE%"
set "APP_VERSION_CODE=%VCODE%"
set "APP_VERSION_NAME=1.%VCODE%"
echo Building version 1.%VCODE% (code %VCODE%)
call "%GRADLE_BAT%" assembleRelease
set "RC=%errorlevel%"
popd
if not "%RC%"=="0" goto :fail

echo.
echo === 3/3  Done ===
set "APK=%~dp0android\app\build\outputs\apk\release\app-release.apk"
if not exist "%APK%" (
  echo Build said OK but the APK was not found at: %APK%
  goto :fail
)
echo APK ready (version 1.%VCODE%):
echo   %APK%
echo Install over the old one with:  adb install -r "%APK%"
echo Or copy it to your phone and open it. If new pages don't show up, clear the app's data or reinstall.
explorer /select,"%APK%"

echo.
echo === Installing on your phone via adb ===
where adb >nul 2>nul
if errorlevel 1 (
  echo adb not found on PATH - skipping the automatic install.
  goto :finish
)
adb start-server >nul 2>nul
adb get-state >nul 2>nul
if errorlevel 1 (
  echo No phone detected. Plug it in, enable USB debugging and accept the prompt, then run:
  echo   adb install -r "%APK%"
  goto :finish
)
adb install -r "%APK%"
if errorlevel 1 (
  echo Install failed - see the message above.
) else (
  echo Installed. Open the app on your phone.
  adb shell monkey -p app.mangadl -c android.intent.category.LAUNCHER 1 >nul 2>nul
)

:finish
echo.
pause
exit /b 0

:fail
echo.
echo BUILD FAILED - scroll up for the error.
pause
exit /b 1
