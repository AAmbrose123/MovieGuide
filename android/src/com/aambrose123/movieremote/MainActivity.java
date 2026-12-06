package com.aambrose123.movieremote;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Environment;
import android.content.SharedPreferences;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.view.KeyEvent;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStreamReader;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Movie Guide Remote: finds Movie Guide on the home Wi-Fi, then shows the remote page the PC serves.
 * The connect screen lives in assets/connect.html; everything after that comes from the PC, so the
 * remote gets new features whenever the PC app updates. The connect screen updates itself too: the remote
 * page saves the PC's newer copy (saveHome) and the app opens that one from then on - no reinstall.
 */
public class MainActivity extends Activity {
    static final String ASSET_HOME = "file:///android_asset/connect.html";
    String HOME = ASSET_HOME;

    /** The connect screen to show: the newer copy a PC gave us (for this install), else the built-in one. */
    String pickHome() {
        try {
            File f = new File(getFilesDir(), "connect.html");
            if (f.isFile() && f.length() > 500 && version().equals(prefs.getString("homeFor", ""))) return "file://" + f.getAbsolutePath();
        } catch (Exception ignored) {
        }
        return ASSET_HOME;
    }
    static final int HTTP_PORT = 47800, UDP_PORT = 47801;

    WebView web;
    SharedPreferences prefs;
    volatile boolean volumeKeys = false;
    volatile boolean discovering = false;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("mg", MODE_PRIVATE);
        web = new WebView(this);
        web.setBackgroundColor(0xff0a0b10);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(true);                         // the updated connect screen is a file in the app's own folder
        HOME = pickHome();
        s.setUserAgentString(s.getUserAgentString() + " MovieGuideRemote/" + version());
        web.addJavascriptInterface(new Bridge(), "MG");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (Build.VERSION.SDK_INT >= 21 && req.isForMainFrame() && !stripQuery(req.getUrl().toString()).startsWith("file:"))
                    v.loadUrl(HOME + "?lost=1");
            }

            @SuppressWarnings("deprecation")
            @Override
            public void onReceivedError(WebView v, int code, String desc, String url) {
                if (url != null && url.startsWith("http")) v.loadUrl(HOME + "?lost=1");
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                return false;                                   // everything stays inside the app
            }
        });
        setContentView(web);
        if (state != null && web.restoreState(state) != null) return;
        web.loadUrl(HOME);
    }

    static String stripQuery(String u) {
        int i = u.indexOf('?');
        return i < 0 ? u : u.substring(0, i);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        checkGithubUpdate();                                // straight from GitHub: no PC needed (on start, then every 10 min)
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        web.evaluateJavascript("(window.mgBack && window.mgBack()) ? 1 : 0", new ValueCallback<String>() {
            @Override
            public void onReceiveValue(String v) {
                if (!"1".equals(v)) finish();
            }
        });
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if (volumeKeys && (k == KeyEvent.KEYCODE_VOLUME_UP || k == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN)
                web.evaluateJavascript("window.mgVol && window.mgVol(" + (k == KeyEvent.KEYCODE_VOLUME_UP ? 1 : -1) + ")", null);
            return true;                                        // the phone's own volume stays put
        }
        return super.dispatchKeyEvent(e);
    }

    String version() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "?";
        }
    }

    void js(final String code) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                web.evaluateJavascript(code, null);
            }
        });
    }

    /** GET /remote/hello on a PC; its JSON if it's Movie Guide, else null. */
    static String hello(String host, int port, int timeoutMs) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://" + host + ":" + port + "/remote/hello").openConnection();
            c.setConnectTimeout(timeoutMs);
            c.setReadTimeout(timeoutMs + 700);
            c.setUseCaches(false);
            if (c.getResponseCode() != 200) return null;
            InputStream in = c.getInputStream();
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] buf = new byte[2048];
            int n;
            while ((n = in.read(buf)) > 0 && bo.size() < 8192) bo.write(buf, 0, n);
            JSONObject o = new JSONObject(bo.toString("UTF-8"));
            if (!"MovieGuide".equals(o.optString("app"))) return null;
            o.put("ip", host);
            if (!o.has("port")) o.put("port", port);
            return o.toString();
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** This phone's IPv4 addresses on Wi-Fi / Ethernet, with their broadcast addresses. */
    static List<InterfaceAddress> lanAddrs() {
        List<InterfaceAddress> out = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (a instanceof Inet4Address && a.isSiteLocalAddress()) out.add(ia);
                }
            }
        } catch (Exception ignored) {
        }
        return out;
    }

    void discover() {
        final Set<String> seen = Collections.synchronizedSet(new HashSet<String>());
        WifiManager.MulticastLock lock = null;
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                lock = wm.createMulticastLock("movieremote");
                lock.acquire();
            }
        } catch (Exception ignored) {
        }
        // 1) shout "who's there?" on the network - Movie Guide answers straight away
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            sock.setSoTimeout(250);
            byte[] msg = "MOVIEGUIDE?".getBytes("UTF-8");
            List<InetAddress> targets = new ArrayList<>();
            for (InterfaceAddress ia : lanAddrs()) if (ia.getBroadcast() != null) targets.add(ia.getBroadcast());
            targets.add(InetAddress.getByName("255.255.255.255"));
            long end = System.currentTimeMillis() + 2200, next = 0;
            int sends = 0;
            byte[] buf = new byte[1024];
            while (System.currentTimeMillis() < end) {
                if (sends < 3 && System.currentTimeMillis() >= next) {
                    for (InetAddress t : targets) {
                        try {
                            sock.send(new DatagramPacket(msg, msg.length, t, UDP_PORT));
                        } catch (Exception ignored) {
                        }
                    }
                    sends++;
                    next = System.currentTimeMillis() + 700;
                }
                try {
                    DatagramPacket pk = new DatagramPacket(buf, buf.length);
                    sock.receive(pk);
                    String s = new String(pk.getData(), 0, pk.getLength(), "UTF-8");
                    if (!s.startsWith("MOVIEGUIDE ")) continue;
                    JSONObject o = new JSONObject(s.substring(11));
                    String ip = pk.getAddress().getHostAddress();
                    o.put("ip", ip);
                    if (seen.add(ip)) js("window.onFound && onFound(" + o.toString() + ")");
                } catch (SocketTimeoutException ignored) {
                } catch (Exception ignored) {
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (sock != null) sock.close();
            if (lock != null) try {
                lock.release();
            } catch (Exception ignored) {
            }
        }
        // 2) nobody answered (some routers block that): knock on every address on this network instead
        if (seen.isEmpty()) {
            ExecutorService ex = Executors.newFixedThreadPool(48);
            Set<String> prefixes = new HashSet<>();
            for (InterfaceAddress ia : lanAddrs()) {
                if (ia.getNetworkPrefixLength() < 16) continue;
                byte[] b = ia.getAddress().getAddress();
                prefixes.add((b[0] & 255) + "." + (b[1] & 255) + "." + (b[2] & 255) + ".");
            }
            for (String pre : prefixes) {
                for (int i = 1; i < 255; i++) {
                    final String ip = pre + i;
                    ex.submit(new Runnable() {
                        @Override
                        public void run() {
                            String j = hello(ip, HTTP_PORT, 700);
                            if (j != null && seen.add(ip)) js("window.onFound && onFound(" + j + ")");
                        }
                    });
                }
            }
            ex.shutdown();
            try {
                ex.awaitTermination(30, TimeUnit.SECONDS);
            } catch (InterruptedException ignored) {
            }
        }
        discovering = false;
        js("window.onDiscoverDone && onDiscoverDone()");
    }

    /** When this app's own code last changed (stamped in by the GitHub build); 0 if unknown. */
    String shellRev() {
        try {
            BufferedReader r = new BufferedReader(new InputStreamReader(getAssets().open("shell_rev.txt"), "UTF-8"));
            String v = r.readLine();
            r.close();
            return v == null ? "0" : v.trim();
        } catch (Exception e) {
            return "0";
        }
    }

    void openExternal(String url) {
        try {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Exception ignored) {
        }
    }

    static final String GH_LATEST = "https://github.com/AAmbrose123/MovieGuide/releases/latest/download/";

    static boolean ghFirst = true;                         // every time the app starts, check straight away

    /** Ask GitHub directly whether a newer phone app is out, so updates arrive even when no PC is around.
     *  Each release carries remote_rev.txt: when the app's code last changed (same number as shell_rev.txt). */
    void checkGithubUpdate() {
        final long now = System.currentTimeMillis();
        if (!ghFirst && now - prefs.getLong("ghChecked", 0) < 10L * 60 * 1000) return;   // then at most every 10 minutes
        ghFirst = false;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    HttpURLConnection c = (HttpURLConnection) new URL(GH_LATEST + "remote_rev.txt").openConnection();
                    c.setConnectTimeout(8000);
                    c.setReadTimeout(8000);
                    c.setInstanceFollowRedirects(true);
                    c.setUseCaches(false);
                    if (c.getResponseCode() != 200) return;
                    BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"));
                    String line = r.readLine();
                    r.close();
                    if (line == null) return;
                    final long latest = Long.parseLong(line.trim());
                    prefs.edit().putLong("ghChecked", now).apply();
                    long mine = 0;
                    try {
                        mine = Long.parseLong(shellRev());
                    } catch (Exception ignored) {
                    }
                    if (mine <= 0 || latest <= mine) return;
                    if (prefs.getLong("ghSnoozeRev", 0) == latest && now < prefs.getLong("ghSnoozeUntil", 0)) return;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            offerUpdate(latest);
                        }
                    });
                } catch (Exception ignored) {
                }
            }
        }).start();
    }

    void offerUpdate(final long rev) {
        if (isFinishing()) return;
        try {
            new android.app.AlertDialog.Builder(this)
                    .setTitle("Update available")
                    .setMessage("A new version of Movie Remote is ready. Download and install it now?")
                    .setPositiveButton("Update", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface d, int w) {
                            new Thread(new Runnable() {
                                @Override
                                public void run() {
                                    downloadAndInstall(GH_LATEST + "MovieGuideRemote.apk");
                                }
                            }).start();
                        }
                    })
                    .setNegativeButton("Later", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface d, int w) {
                            prefs.edit().putLong("ghSnoozeRev", rev).putLong("ghSnoozeUntil", System.currentTimeMillis() + 24L * 3600 * 1000).apply();
                        }
                    })
                    .show();
        } catch (Exception ignored) {
        }
    }

    /** Download the new APK with Android's download manager, then open the installer ("Install" is all that's left). */
    void downloadAndInstall(String url) {
        try {
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
            if (dir != null) {
                File old = new File(dir, "MovieGuideRemote.apk");
                if (old.exists()) old.delete();
            }
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
            req.setTitle("Movie Remote update");
            req.setMimeType("application/vnd.android.package-archive");
            req.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, "MovieGuideRemote.apk");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE);
            long id = dm.enqueue(req);
            long end = System.currentTimeMillis() + 5 * 60 * 1000;
            while (System.currentTimeMillis() < end) {
                Thread.sleep(400);
                Cursor c = dm.query(new DownloadManager.Query().setFilterById(id));
                if (c == null) continue;
                try {
                    if (!c.moveToFirst()) continue;
                    int status = c.getInt(c.getColumnIndex(DownloadManager.COLUMN_STATUS));
                    long done = c.getLong(c.getColumnIndex(DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR));
                    long total = c.getLong(c.getColumnIndex(DownloadManager.COLUMN_TOTAL_SIZE_BYTES));
                    if (status == DownloadManager.STATUS_SUCCESSFUL) {
                        js("window.mgUpdate && mgUpdate('install', 100)");
                        Intent i = new Intent(Intent.ACTION_VIEW);
                        i.setDataAndType(dm.getUriForDownloadedFile(id), "application/vnd.android.package-archive");
                        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(i);
                        return;
                    }
                    if (status == DownloadManager.STATUS_FAILED) break;
                    int pct = total > 0 ? (int) (done * 100 / total) : 0;
                    js("window.mgUpdate && mgUpdate('progress', " + pct + ")");
                } finally {
                    c.close();
                }
            }
        } catch (Exception ignored) {
        }
        // something went wrong: let the browser fetch it instead
        js("window.mgUpdate && mgUpdate('browser', 0)");
        openExternal(url);
    }

    /** What the web pages can call as window.MG.* */
    class Bridge {
        @JavascriptInterface
        public String get(String k) {
            return prefs.getString(k, "");
        }

        @JavascriptInterface
        public void set(String k, String v) {
            prefs.edit().putString(k, v).apply();
        }

        @JavascriptInterface
        public String version() {
            return MainActivity.this.version();
        }

        @JavascriptInterface
        public String shellRev() {
            return MainActivity.this.shellRev();
        }

        /** Keep a newer connect screen the PC handed over; the app opens it from the next start (or Pick another PC). */
        @JavascriptInterface
        public boolean saveHome(String html, String rev) {
            if (html == null || html.length() < 500 || html.length() > 2000000 || !html.contains("MG.discover")) return false;
            try {
                File tmp = new File(getFilesDir(), "connect.tmp"), f = new File(getFilesDir(), "connect.html");
                java.io.FileOutputStream o = new java.io.FileOutputStream(tmp);
                o.write(html.getBytes("UTF-8"));
                o.close();
                if (!tmp.renameTo(f)) return false;
                prefs.edit().putString("homeRev", rev == null ? "" : rev).putString("homeFor", version()).apply();
                HOME = pickHome();
                return true;
            } catch (Exception e) {
                return false;
            }
        }

        @JavascriptInterface
        public String homeRev() {
            return version().equals(prefs.getString("homeFor", "")) ? prefs.getString("homeRev", "") : "";
        }

        @JavascriptInterface
        public void update(final String url) {
            if (url == null || !url.startsWith("https://")) return;
            new Thread(new Runnable() {
                @Override
                public void run() {
                    downloadAndInstall(url);
                }
            }).start();
        }

        @JavascriptInterface
        public void openExternal(String url) {
            if (url != null && url.startsWith("https://")) MainActivity.this.openExternal(url);
        }

        @JavascriptInterface
        public void volumeKeys(boolean on) {
            volumeKeys = on;
        }

        @JavascriptInterface
        public void vibrate(int ms) {
            try {
                Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
                if (v == null) return;
                if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createOneShot(Math.max(1, Math.min(ms, 200)), VibrationEffect.DEFAULT_AMPLITUDE));
                else v.vibrate(Math.max(1, Math.min(ms, 200)));
            } catch (Exception ignored) {
            }
        }

        @JavascriptInterface
        public void open(final String url) {
            if (url == null || !url.startsWith("http://")) return;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    web.loadUrl(url);
                }
            });
        }

        // watching on the phone: hide the status + navigation bars (swipe from an edge brings them back for a moment),
        // use the whole screen including the camera cut-out, and keep the screen on
        @JavascriptInterface
        public void immersive(final boolean on) {
            runOnUiThread(new Runnable() {
                public void run() {
                    android.view.Window w = getWindow();
                    if (Build.VERSION.SDK_INT >= 30) {
                        android.view.WindowInsetsController c = w.getInsetsController();
                        w.setDecorFitsSystemWindows(!on);
                        if (c != null) {
                            if (on) {
                                c.setSystemBarsBehavior(android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                                c.hide(android.view.WindowInsets.Type.systemBars());
                            } else {
                                c.show(android.view.WindowInsets.Type.systemBars());
                            }
                        }
                    }
                    if (on) {
                        w.getDecorView().setSystemUiVisibility(android.view.View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                                | android.view.View.SYSTEM_UI_FLAG_FULLSCREEN | android.view.View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                                | android.view.View.SYSTEM_UI_FLAG_LAYOUT_STABLE | android.view.View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | android.view.View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
                        w.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    } else {
                        w.getDecorView().setSystemUiVisibility(0);
                        w.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    }
                    if (Build.VERSION.SDK_INT >= 28) {
                        android.view.WindowManager.LayoutParams lp = w.getAttributes();
                        lp.layoutInDisplayCutoutMode = on ? 1 : 0;      // SHORT_EDGES while watching, default otherwise
                        w.setAttributes(lp);
                    }
                }
            });
        }

        // "auto" | "landscape" | "portrait"
        @JavascriptInterface
        public void orientation(final String mode) {
            runOnUiThread(new Runnable() {
                public void run() {
                    setRequestedOrientation("landscape".equals(mode) ? 6 : "portrait".equals(mode) ? 7 : -1);
                }
            });
        }

        // watch on this phone: hand the stream from the PC to a video player app (VLC, the phone's own player...)
        @JavascriptInterface
        public boolean playVideo(final String url, final String title, final String mime) {
            if (url == null || !url.startsWith("http://")) return false;
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        Intent i = new Intent(Intent.ACTION_VIEW);
                        i.setDataAndType(Uri.parse(url), mime == null || mime.isEmpty() ? "video/*" : mime);
                        if (title != null) { i.putExtra("title", title); i.putExtra(Intent.EXTRA_TITLE, title); }
                        Intent c = Intent.createChooser(i, "Watch with");
                        c.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(c);
                    } catch (Exception e) {
                        web.evaluateJavascript("window.toast && toast('No video player app found - install VLC from the Play Store')", null);
                    }
                }
            });
            return true;
        }

        @JavascriptInterface
        public void home() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    web.loadUrl(HOME + "?pick=1");
                }
            });
        }

        @JavascriptInterface
        public void discover() {
            if (discovering) return;
            discovering = true;
            new Thread(new Runnable() {
                @Override
                public void run() {
                    MainActivity.this.discover();
                }
            }).start();
        }

        @JavascriptInterface
        public void probe(final String host, final int port) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    String j = hello(host, port, 2500);
                    js("window.onProbe && onProbe(" + (j == null ? "null" : j) + ", " + JSONObject.quote(host) + ")");
                }
            }).start();
        }
    }
}
