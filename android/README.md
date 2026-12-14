# manga-dl-android

The Android app for [Manga DL](../README.md). It is a thin native shell (a Java activity with a
`WebView`) around the same Python server and web interface as the PC version. The Python code runs
on the phone through [Chaquopy](https://chaquo.com/chaquopy/), so there is one code base for both
platforms.

> **Status:** personal project in active development.

## How it works

- `app/src/main/java/app/mangadl/MainActivity.java` starts the Python server and shows its pages in
  a `WebView`.
- `sync.py` copies the PC project's Python files, `static/`, `data/` and `plugins/` into this Android
  project (as Chaquopy sources and assets) before each build. On first run the app copies the web
  files to its own storage.
- Python dependencies (`requests`, `beautifulsoup4`, `flask`) are installed by Chaquopy at build time.

Minimum Android version: 7.0 (API 24). Built for `arm64-v8a` and `x86_64`.

## Build

You need JDK 17, the Android SDK and **Gradle 8.x** (the project uses Android Gradle Plugin 8.5.2 and
Chaquopy 16, which do not work with Gradle 9; 8.7 is known to work). There is no Gradle wrapper in
the repository yet.

```bash
python android/sync.py                 # stage the Python and web files
cd android
gradle assembleRelease                 # or assembleDebug
```

On Windows, `build_android.bat` in the repository root runs both steps (edit the Python path at its
top first).

The version can be set with the `APP_VERSION_CODE` and `APP_VERSION_NAME` environment variables.
GitHub Actions can also build the APK (`.github/workflows/build-apk.yml`).

> This project currently lives inside the PC repository because `sync.py` reads the PC project's files
> from the folder above `android/`.

## Responsible use

The app does not host or distribute any manga. See the *Responsible use* section of the main
[README](../README.md): you are responsible for following the law and each site's terms.

## License

[MIT](LICENSE)
