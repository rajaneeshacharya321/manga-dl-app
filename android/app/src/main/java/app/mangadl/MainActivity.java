package app.mangadl;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.SystemClock;
import android.provider.DocumentsContract;
import android.provider.Settings;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.Socket;

/** Shows the Manga DL web UI (served by the embedded Flask server) full screen. */
public class MainActivity extends AppCompatActivity {

    static final String UA_TAG = " MangaDLApp/1";
    private static volatile boolean serverStarted = false;

    private WebView web;
    private FrameLayout root;
    private PreloaderView preloader;       // start-up screen, shown until the first page has loaded
    private ProgressBar pageBar;            // thin bar at the top while a page inside the app is loading
    private boolean splashDone = false;
    private long lastBackAt = 0;           // for "press back again to exit" on Home
    private boolean volumeKeysTurnPages = false;
    private int port = 0;

    // Settings > Browse: permission first (once), then the system folder picker.
    private final ActivityResultLauncher<Uri> folderPicker =
            registerForActivityResult(new ActivityResultContracts.OpenDocumentTree(), this::onTreePicked);
    private final ActivityResultLauncher<Intent> allFilesScreen =
            registerForActivityResult(new ActivityResultContracts.StartActivityForResult(), r -> {
                if (Build.VERSION.SDK_INT >= 30) openPickerIfAllowed(Environment.isExternalStorageManager());
            });
    private final ActivityResultLauncher<String> writePermission =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), this::openPickerIfAllowed);

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0F1013"));
        setContentView(root);

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0F1013"));
        web.setVisibility(View.INVISIBLE);
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // Thin accent bar along the top edge: page loads inside the app (a search, a chapter list) show progress here.
        pageBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        pageBar.setMax(100);
        pageBar.setProgressTintList(ColorStateList.valueOf(Color.parseColor("#5C9AFF")));
        pageBar.setProgressBackgroundTintList(ColorStateList.valueOf(Color.TRANSPARENT));
        pageBar.setVisibility(View.GONE);
        root.addView(pageBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (3 * getResources().getDisplayMetrics().density)));

        // Start-up screen on top of everything until the first page is ready.
        preloader = new PreloaderView(this);
        root.addView(preloader, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUserAgentString(s.getUserAgentString() + UA_TAG);
        web.addJavascriptInterface(new Bridge(), "MangaDLNative");
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView v, int p) {
                if (!splashDone) return;
                if (p >= 100) { pageBar.setVisibility(View.GONE); return; }
                pageBar.setVisibility(View.VISIBLE);
                pageBar.setProgress(Math.max(p, 8));
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
                applyReaderMode(false, false, false);       // each page starts as a normal page; the reader asks for more
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (!splashDone) {
                    splashDone = true;
                    preloader.setStatus("Ready");
                    // Hold for a beat so a fast start doesn't flash the splash, then fade it out.
                    v.postDelayed(() -> preloader.dismiss(null), 450);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                Uri u = req.getUrl();
                String host = u.getHost();
                if ("127.0.0.1".equals(host) || "localhost".equals(host)) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;
            }
        });

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() { onBackButton(); }
        });

        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }

        startServer();
    }

    /**
     * The phone's back button. The page decides (window.__appBack in sidebar.js): Home asks to quit, Explore/Settings
     * go to Home, a search goes back to the empty search box, everything else goes back one step in the app.
     */
    private void onBackButton() {
        if (!splashDone || web.getUrl() == null) { exitOnSecondPress(); return; }
        web.evaluateJavascript("window.__appBack ? window.__appBack() : 'native'", value -> {
            String r = value == null ? "" : value.replace("\"", "");
            if ("handled".equals(r)) return;
            if ("exit".equals(r)) { exitOnSecondPress(); return; }
            fallbackBack();
        });
    }

    /** Pages without the shared script (settings sub-pages, the reader). */
    private void fallbackBack() {
        String url = web.getUrl();
        String path = url == null ? "/" : Uri.parse(url).getPath();
        String home = "http://127.0.0.1:" + port + "/";
        if (path == null || path.isEmpty() || "/".equals(path)) exitOnSecondPress();
        else if ("/settings".equals(path) || "/explore".equals(path)) web.loadUrl(home);
        else if (web.canGoBack()) web.goBack();
        else web.loadUrl(home);
    }

    private void exitOnSecondPress() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastBackAt < 2000) { finish(); return; }
        lastBackAt = now;
        Toast.makeText(this, "Press back again to exit", Toast.LENGTH_SHORT).show();
    }

    private void startServer() {
        new Thread(() -> {
            try {
                runOnUiThread(() -> preloader.setStatus("Starting Python..."));
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                Python py = Python.getInstance();
                final PyObject mod = py.getModule("android_main");
                runOnUiThread(() -> preloader.setStatus("Starting the server..."));
                if (!serverStarted) {
                    serverStarted = true;
                    final String assets = unpackAssets();
                    File ext = getExternalFilesDir(null);
                    final String extPath = ext != null ? ext.getAbsolutePath() : "";
                    final String version = String.valueOf(getPackageManager().getPackageInfo(getPackageName(), 0).lastUpdateTime);
                    Thread server = new Thread(() -> mod.callAttr("start",
                            getFilesDir().getAbsolutePath(), extPath, assets, version), "mangadl-server");
                    server.setDaemon(true);
                    server.start();
                }
                port = mod.callAttr("port").toInt();
                for (int i = 0; i < 150; i++) {
                    try (Socket sock = new Socket()) {
                        sock.connect(new InetSocketAddress("127.0.0.1", port), 300);
                        break;
                    } catch (Exception e) {
                        Thread.sleep(200);
                    }
                }
                runOnUiThread(() -> {
                    preloader.setStatus("Loading your library...");
                    web.setVisibility(View.VISIBLE);            // behind the splash, so the page can render while it fades
                    web.loadUrl("http://127.0.0.1:" + port + "/");
                });
                startService(new Intent(this, KeepAliveService.class));
                // Safety net: never leave the splash up if the first page's finish callback doesn't come.
                runOnUiThread(() -> web.postDelayed(() -> {
                    if (!splashDone) { splashDone = true; preloader.dismiss(null); }
                }, 12000));
            } catch (Throwable t) {
                runOnUiThread(() -> preloader.setError("Couldn't start - tap to retry", this::startServer));
            }
        }, "mangadl-boot").start();
    }

    /** Copies assets/mangadl/** into the cache folder and returns it (Python then seeds from it). */
    private String unpackAssets() throws Exception {
        File out = new File(getCacheDir(), "assets_unpacked");
        copyAssetDir("mangadl", out);
        return out.getAbsolutePath();
    }

    private void copyAssetDir(String assetPath, File dest) throws Exception {
        String[] list = getAssets().list(assetPath);
        if (list == null || list.length == 0) {
            dest.getParentFile().mkdirs();
            try (InputStream in = getAssets().open(assetPath); FileOutputStream o = new FileOutputStream(dest)) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) o.write(buf, 0, n);
            }
            return;
        }
        dest.mkdirs();
        for (String name : list) copyAssetDir(assetPath + "/" + name, new File(dest, name));
    }

    /** Called from the web UI: window.MangaDLNative.solve(siteId, url). */
    class Bridge {
        @JavascriptInterface
        public void solve(String siteId, String url) {
            Intent i = new Intent(MainActivity.this, SolveActivity.class);
            i.putExtra("url", url);
            i.putExtra("siteId", siteId);
            i.putExtra("port", port);
            startActivity(i);
        }

        @JavascriptInterface
        public boolean isApp() { return true; }

        /** The reader page: hide the system bars, keep the screen on, turn pages with the volume keys. */
        @JavascriptInterface
        public void setReaderMode(boolean immersive, boolean keepAwake, boolean volumeKeys) {
            runOnUiThread(() -> applyReaderMode(immersive, keepAwake, volumeKeys));
        }

        /** Answers later through window.onFolderPicked({path} or {error}). */
        @JavascriptInterface
        public void pickFolder() { runOnUiThread(MainActivity.this::startFolderPick); }

        /** Settings > Updates: relaunch the app so a staged web update takes effect. */
        @JavascriptInterface
        public void restartApp() { runOnUiThread(MainActivity.this::relaunch); }

        /** Settings > Updates: hand a downloaded APK (inside the app's files folder) to the system installer. */
        @JavascriptInterface
        public void installApk(String path) { runOnUiThread(() -> installApkFile(path)); }
    }

    private void relaunch() {
        Intent i = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (i == null) return;
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        android.app.PendingIntent pi = android.app.PendingIntent.getActivity(this, 0, i,
                android.app.PendingIntent.FLAG_IMMUTABLE | android.app.PendingIntent.FLAG_CANCEL_CURRENT);
        android.app.AlarmManager am = (android.app.AlarmManager) getSystemService(ALARM_SERVICE);
        am.set(android.app.AlarmManager.RTC, System.currentTimeMillis() + 500, pi);
        stopService(new Intent(this, KeepAliveService.class));
        android.os.Process.killProcess(android.os.Process.myPid());
    }

    private void installApkFile(String path) {
        try {
            File f = new File(path).getCanonicalFile();
            if (!f.getPath().startsWith(getFilesDir().getCanonicalPath()) || !f.isFile()) {
                Toast.makeText(this, "Update file not found", Toast.LENGTH_LONG).show();
                return;
            }
            if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
                Toast.makeText(this, "Allow installs from Manga DL, then tap Update again", Toast.LENGTH_LONG).show();
                startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
                return;
            }
            Uri uri = androidx.core.content.FileProvider.getUriForFile(this, getPackageName() + ".fileprovider", f);
            Intent i = new Intent(Intent.ACTION_VIEW);
            i.setDataAndType(uri, "application/vnd.android.package-archive");
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Exception e) {
            Toast.makeText(this, "Couldn't start the install: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void applyReaderMode(boolean immersive, boolean keepAwake, boolean volumeKeys) {
        volumeKeysTurnPages = volumeKeys;
        if (keepAwake) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        WindowInsetsControllerCompat bars = WindowCompat.getInsetsController(getWindow(), root);
        if (immersive) {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsetsCompat.Type.systemBars());
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = getWindow().getAttributes();
                lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
                getWindow().setAttributes(lp);
            }
        } else {
            bars.show(WindowInsetsCompat.Type.systemBars());
        }
    }

    /** Volume keys turn pages while the reader asks for it; every other time they stay the phone's volume keys. */
    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (volumeKeysTurnPages && (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            if (event.getRepeatCount() == 0) {
                web.evaluateJavascript("window.onVolumeKey && window.onVolumeKey('"
                        + (keyCode == KeyEvent.KEYCODE_VOLUME_UP ? "up" : "down") + "')", null);
            }
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    public boolean onKeyUp(int keyCode, KeyEvent event) {
        if (volumeKeysTurnPages && (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN)) return true;
        return super.onKeyUp(keyCode, event);
    }

    private void startFolderPick() {
        if (Build.VERSION.SDK_INT >= 30) {
            if (Environment.isExternalStorageManager()) { openPickerIfAllowed(true); return; }
            try {
                allFilesScreen.launch(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } catch (Exception e) {
                allFilesScreen.launch(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
            }
        } else {
            writePermission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE);
        }
    }

    private void openPickerIfAllowed(boolean allowed) {
        if (!allowed) { sendFolder("error", "Storage access wasn't allowed, so the folder is unchanged."); return; }
        try {
            folderPicker.launch(null);
        } catch (Exception e) {
            sendFolder("error", "No folder picker on this phone; type the path instead.");
        }
    }

    private void onTreePicked(Uri tree) {
        if (tree == null) { sendFolder("path", ""); return; }
        String path = realPath(tree);
        if (path == null) sendFolder("error", "Pick a folder on the phone or SD card, not a cloud or app location.");
        else sendFolder("path", path);
    }

    /** The server writes with plain file paths, so turn the picker's content:// address into one. */
    private static String realPath(Uri tree) {
        String id = DocumentsContract.getTreeDocumentId(tree);
        if (id.startsWith("raw:")) return id.substring(4);
        if ("com.android.providers.downloads.documents".equals(tree.getAuthority()) && "downloads".equals(id)) {
            return Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS).getAbsolutePath();
        }
        if (!"com.android.externalstorage.documents".equals(tree.getAuthority())) return null;
        String[] parts = id.split(":", 2);
        File base;
        if ("primary".equals(parts[0])) base = Environment.getExternalStorageDirectory();
        else if ("home".equals(parts[0])) base = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS);
        else base = new File("/storage", parts[0]);
        return parts.length < 2 || parts[1].isEmpty() ? base.getAbsolutePath() : new File(base, parts[1]).getAbsolutePath();
    }

    private void sendFolder(String key, String value) {
        web.evaluateJavascript("window.onFolderPicked && window.onFolderPicked({" + key + ":" + JSONObject.quote(value) + "})", null);
    }

    @Override
    protected void onDestroy() {
        if (web != null) { root.removeView(web); web.destroy(); }
        super.onDestroy();
    }
}
