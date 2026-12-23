package me.i234.benoit08.devarchive;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.database.Cursor;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.content.MutableContextWrapper;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.util.Log;
import android.provider.MediaStore.Downloads;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.JsResult;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;

import static me.i234.benoit08.devarchive.DownloadFile.ORIGIN;
import static me.i234.benoit08.devarchive.DownloadFile.trusted;

public final class MainActivity extends Activity {
    private static final String TAG = "DevArchiveUI";
    private static final int PICK_FILE = 1;
    // Only retained during an immediate Activity replacement in this process.
    private static final class Browser {
        final MutableContextWrapper context;
        final WebView view;
        ValueCallback<Uri[]> picker;
        boolean multiple;
        boolean downloading;
        boolean atLogin;

        Browser(Activity activity) {
            context = new MutableContextWrapper(activity);
            view = new WebView(context);
        }
    }

    private Browser browser;
    private WebView web;
    private boolean retained;
    private boolean backPending;
    private AlertDialog prompt;

    private void message(String text) {
        Toast.makeText(getApplicationContext(), text, Toast.LENGTH_LONG).show();
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Log.d(TAG, state == null ? "create" : "recreate");
        FrameLayout frame = new FrameLayout(this);
        Browser previous = (Browser) getLastNonConfigurationInstance();
        browser = previous != null ? previous : new Browser(this);
        browser.context.setBaseContext(this);
        web = browser.view;
        frame.addView(web);
        if (Build.VERSION.SDK_INT >= 35) {
            frame.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(frame);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportMultipleWindows(true); // No onCreateWindow: reject popup windows from embedded documents.
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (previous == null) settings.setUserAgentString(settings.getUserAgentString() + " DevArchiveAndroid/1");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (!request.isForMainFrame()) return false;
                Uri uri = request.getUrl();
                if (!trusted(uri.toString())) return true;
                if (request.hasGesture() && "GET".equals(request.getMethod())
                        && uri.getPath().matches("/versions/[0-9]+/(original|file)")) {
                    Log.d(TAG, "download navigation");
                    download(uri.toString());
                    return true;
                }
                return false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (!trusted(url)) return;
                boolean login = "/login".equals(Uri.parse(url).getPath());
                if (login || browser.atLogin) view.clearHistory();
                browser.atLogin = login;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (!request.isForMainFrame() || isFinishing()) return;
                prompt = new AlertDialog.Builder(MainActivity.this)
                    .setTitle("DevArchive에 연결할 수 없습니다")
                    .setMessage("네트워크 연결을 확인하고 다시 시도하세요.")
                    .setPositiveButton("다시 시도", (dialog, which) -> view.reload())
                    .setNegativeButton("뒤로", (dialog, which) -> onBackPressed()).show();
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onJsBeforeUnload(WebView view, String url, String text, JsResult result) {
                if (!trusted(url) || isFinishing()) {
                    result.cancel();
                    return true;
                }
                prompt = new AlertDialog.Builder(MainActivity.this)
                    .setMessage("저장하지 않은 편집 내용을 폐기하고 이동할까요?")
                    .setNegativeButton("유지", (dialog, which) -> result.cancel())
                    .setPositiveButton("폐기", (dialog, which) -> result.confirm())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                int mode = params.getMode();
                if (browser.picker != null || !trusted(view.getUrl()) ||
                        (mode != FileChooserParams.MODE_OPEN && mode != FileChooserParams.MODE_OPEN_MULTIPLE)) {
                    callback.onReceiveValue(null);
                    return true;
                }
                browser.picker = callback;
                browser.multiple = mode == FileChooserParams.MODE_OPEN_MULTIPLE;
                // Only a top-level file control may open the system picker.
                view.evaluateJavascript("window.archivePick ? window.archivePick() : document.activeElement?.matches('input[type=file]')", active -> {
                    if (browser.picker != callback) return;
                    if (isDestroyed() || !"true".equals(active) || !trusted(view.getUrl())) {
                        finishPicker(null);
                        return;
                    }
                    try {
                        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
                            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, browser.multiple);
                        startActivityForResult(intent, PICK_FILE);
                    } catch (ActivityNotFoundException | SecurityException error) {
                        finishPicker(null);
                        message("파일 선택 앱을 열 수 없습니다.");
                    }
                });
                return true;
            }
        });
        web.setDownloadListener((url, agent, disposition, type, size) -> {
            Log.d(TAG, "download listener");
            download(url);
        });
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::onBackPressed);
        }
        if (previous != null) {
            Log.d(TAG, "retained WebView");
            web.requestLayout();
        } else if (state == null || web.restoreState(state) == null) {
            web.loadUrl(ORIGIN + "/");
        }
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        Log.d(TAG, "configuration changed");
    }

    private void download(String url) {
        if (!trusted(url) || !trusted(web.getUrl())) return;
        if (browser.downloading) {
            message("진행 중인 다운로드가 끝난 후 다시 시도하세요.");
            return;
        }
        String cookies = CookieManager.getInstance().getCookie(url);
        if (cookies == null || cookies.isEmpty()) {
            message("다시 로그인한 후 다운로드하세요.");
            return;
        }
        browser.downloading = true;
        message("다운로드 중…");
        new Thread(() -> {
            String result;
            try {
                saveDownload(url, cookies);
                Log.d(TAG, "download published");
                result = "다운로드 폴더에 저장했습니다.";
            } catch (IOException | RuntimeException error) {
                Log.d(TAG, "download failed");
                result = "저장 실패. 로그인, 문서 권한, 연결 및 저장 공간을 확인하세요.";
            }
            final String notice = result;
            runOnUiThread(() -> {
                browser.downloading = false;
                message(notice);
            });
        }, "DevArchive-download").start();
    }

    private void saveDownload(String url, String cookies) throws IOException {
        ContentResolver resolver = getContentResolver();
        HttpsURLConnection connection = (HttpsURLConnection) new URL(url).openConnection();
        Uri item = null;
        try {
            // DownloadManager may forward custom headers on redirects. Never follow a redirect with a session.
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(60000);
            connection.setRequestProperty("Accept-Encoding", "identity");
            connection.setRequestProperty("Cookie", cookies);
            DownloadFile file = new DownloadFile(connection.getResponseCode(),
                    connection.getHeaderField("Content-Disposition"), connection.getContentType(),
                    connection.getContentLengthLong());
            ContentValues values = new ContentValues();
            values.put(Downloads.DISPLAY_NAME, file.name);
            values.put(Downloads.MIME_TYPE, file.mime);
            values.put(Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
            values.put(Downloads.IS_PENDING, 1);
            item = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values);
            if (item == null) throw new IOException();
            try (InputStream input = connection.getInputStream(); OutputStream output = resolver.openOutputStream(item)) {
                if (output == null) throw new IOException();
                file.copy(input, output);
            }
            // A pending MediaStore row can have a stale SIZE until it is published.
            try (ParcelFileDescriptor fd = resolver.openFileDescriptor(item, "r")) {
                if (fd == null || (file.size >= 0 && fd.getStatSize() != file.size)) throw new IOException();
            }
            if ("application/pdf".equals(file.mime)) {
                try (InputStream saved = resolver.openInputStream(item)) {
                    if (saved == null) throw new IOException();
                    DownloadFile.checkPdf(saved);
                }
            }
            try (Cursor row = resolver.query(item, new String[]{Downloads.DISPLAY_NAME, Downloads.MIME_TYPE},
                    null, null, null)) {
                if (row == null || !row.moveToFirst() || !file.matches(row.getString(0),row.getString(1)))
                    throw new IOException();
            }
            values.clear();
            values.put(Downloads.IS_PENDING, 0);
            if (resolver.update(item, values, null, null) != 1) throw new IOException();
            item = null;
        } finally {
            connection.disconnect();
            if (item != null) resolver.delete(item, null, null);
        }
    }

    private void finishPicker(Uri[] files) {
        ValueCallback<Uri[]> callback = browser.picker;
        browser.picker = null;
        if (callback != null) {
            Log.d(TAG, files == null ? "picker cancelled or denied" : "picker accepted");
            callback.onReceiveValue(files);
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != PICK_FILE || browser.picker == null) return;
        ClipData selection = result == RESULT_OK && data != null ? data.getClipData() : null;
        Uri[] files;
        if (selection != null) {
            files = new Uri[selection.getItemCount()];
            for (int i = 0; i < files.length; i++) files[i] = selection.getItemAt(i).getUri();
        } else {
            files = WebChromeClient.FileChooserParams.parseResult(result, data);
        }
        if (result != RESULT_OK || files == null || files.length == 0 || (!browser.multiple && files.length > 1)) {
            finishPicker(null);
            return;
        }
        for (Uri file : files) {
            if (file == null || !"content".equals(file.getScheme()) || file.getAuthority() == null
                    || checkUriPermission(file, android.os.Process.myPid(), android.os.Process.myUid(),
                        Intent.FLAG_GRANT_READ_URI_PERMISSION) != PackageManager.PERMISSION_GRANTED) {
                finishPicker(null);
                message("읽을 수 있는 파일을 다시 선택하세요.");
                return;
            }
        }
        finishPicker(files);
    }

    @Override
    public void onBackPressed() {
        if (backPending || isFinishing() || browser.picker != null) return;
        WindowInsets insets = web.getRootWindowInsets();
        if (Build.VERSION.SDK_INT >= 30 && insets != null && insets.isVisible(WindowInsets.Type.ime())) {
            getSystemService(InputMethodManager.class).hideSoftInputFromWindow(web.getWindowToken(), 0);
            return;
        }
        if (!trusted(web.getUrl())) {
            leavePage();
            return;
        }
        backPending = true;
        checkBack(false);
    }

    private void checkBack(boolean discard) {
        String page = web.getUrl();
        web.evaluateJavascript("window.archiveBack ? window.archiveBack(" + discard + ") : 'leave'", reply -> {
            if (isDestroyed() || isFinishing() || !page.equals(web.getUrl())) {
                backPending = false;
                return;
            }
            if ("\"dirty\"".equals(reply)) {
                prompt = new AlertDialog.Builder(this)
                    .setMessage("저장하지 않은 편집 내용이 있습니다.")
                    .setNegativeButton("유지", (dialog, which) -> backPending = false)
                    .setPositiveButton("폐기", (dialog, which) -> {
                        if (page.equals(web.getUrl())) checkBack(true);
                        else backPending = false;
                    })
                    .setOnCancelListener(dialog -> backPending = false).show();
                return;
            }
            if ("\"leave\"".equals(reply)) leavePage();
            backPending = false;
        });
    }

    private void leavePage() {
        if (web.canGoBack()) web.goBack();
        else finish();
    }

    @Override
    public Object onRetainNonConfigurationInstance() {
        retained = true;
        return browser;
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        web.saveState(state);
        super.onSaveInstanceState(state);
    }

    @Override
    protected void onDestroy() {
        if (prompt != null && prompt.isShowing()) prompt.cancel();
        if (web.getParent() instanceof ViewGroup) ((ViewGroup) web.getParent()).removeView(web);
        if (retained) {
            web.setDownloadListener(null);
            web.setWebChromeClient(null);
            web.setWebViewClient(new WebViewClient());
            browser.context.setBaseContext(getApplicationContext());
        } else {
            finishPicker(null);
            web.destroy();
        }
        super.onDestroy();
    }
}
