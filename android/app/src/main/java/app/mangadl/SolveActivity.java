package app.mangadl;

import android.annotation.SuppressLint;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import androidx.appcompat.app.AppCompatActivity;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * The "Solve" screen on the phone: opens the site in a real WebView, and as soon as Cloudflare's cf_clearance cookie
 * exists it sends the cookies + this WebView's User-Agent to the local server (netguard.save_clearance) and closes.
 */
public class SolveActivity extends AppCompatActivity {

    private WebView web;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean done = false;
    private String url, siteId;
    private int port;
    private int ticks = 0;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        url = getIntent().getStringExtra("url");
        siteId = getIntent().getStringExtra("siteId");
        port = getIntent().getIntExtra("port", 5000);

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0F1013"));
        setContentView(web);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        // Keep the real WebView User-Agent: Cloudflare ties the cookie to it, and the server sends the same one afterwards.
        web.setWebViewClient(new WebViewClient());
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);
        web.loadUrl(url);
        Toast.makeText(this, "Tick the check if it shows up. This closes by itself when it works.", Toast.LENGTH_LONG).show();
        handler.postDelayed(poll, 1000);
    }

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            if (done) return;
            String raw = CookieManager.getInstance().getCookie(url);
            if (raw != null && raw.contains("cf_clearance=")) {
                done = true;
                send(raw);
                return;
            }
            if (++ticks < 300) handler.postDelayed(this, 1000);
            else finish();
        }
    };

    private void send(final String rawCookies) {
        final String ua = web.getSettings().getUserAgentString();
        final String host = android.net.Uri.parse(url).getHost();
        new Thread(() -> {
            boolean ok = false;
            try {
                JSONArray arr = new JSONArray();
                for (String part : rawCookies.split(";")) {
                    int eq = part.indexOf('=');
                    if (eq < 1) continue;
                    JSONObject c = new JSONObject();
                    c.put("name", part.substring(0, eq).trim());
                    c.put("value", part.substring(eq + 1).trim());
                    c.put("domain", host);
                    c.put("path", "/");
                    arr.put(c);
                }
                JSONObject body = new JSONObject();
                body.put("site_id", siteId);
                body.put("url", url);
                body.put("ua", ua);
                body.put("cookies", arr);
                HttpURLConnection conn = (HttpURLConnection) new URL("http://127.0.0.1:" + port + "/api/solve_result").openConnection();
                conn.setRequestMethod("POST");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                try (OutputStream o = conn.getOutputStream()) { o.write(body.toString().getBytes("UTF-8")); }
                ok = conn.getResponseCode() == 200;
            } catch (Exception ignored) { }
            final boolean fin = ok;
            runOnUiThread(() -> {
                Toast.makeText(this, fin ? "Check passed. Tap Verify to re-test the site." : "Couldn't save the result.", Toast.LENGTH_LONG).show();
                finish();
            });
        }).start();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacks(poll);
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
