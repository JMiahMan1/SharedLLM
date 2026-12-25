package com.jarvis.familygames;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.UiModeManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.window.OnBackInvokedDispatcher;

/**
 * The family games as an app: phones and tablets get the touch page, an Android TV the list for the
 * remote. The games themselves live on the server, so a new version of a game needs no new app. The
 * app adds what a page cannot do in a WebView: the share sheet, a screen that stays on, the whole
 * screen, the TV's Back key and a way out when there is no connection.
 */
public class GamesActivity extends Activity {
    /** Back for the page that has the remote; true when the page used it. */
    private static final String BACK = "(function(){var d=document;try{while(d.activeElement&&d.activeElement"
            + ".contentDocument)d=d.activeElement.contentDocument}catch(e){}var e=new KeyboardEvent('keydown',"
            + "{key:'GoBack',bubbles:true,cancelable:true});d.dispatchEvent(e);return e.defaultPrevented})()";

    private final Address address = new Address(BuildConfig.GAMES_URL);
    private boolean tv;
    private boolean failed;
    private FrameLayout frame;
    private WebView page;
    private View offline;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        UiModeManager mode = getSystemService(UiModeManager.class);
        tv = mode.getCurrentModeType() == Configuration.UI_MODE_TYPE_TELEVISION
                || getPackageManager().hasSystemFeature(PackageManager.FEATURE_LEANBACK);
        frame = new FrameLayout(this);
        frame.setBackgroundColor(night());
        setContentView(frame);
        useWholeScreen();
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) WebView.setWebContentsDebuggingEnabled(true);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
        }
        buildPage();
        // After Android closed the app in the background, the same game comes back.
        if (state == null || page.restoreState(state) == null) page.loadUrl(address.opened(getIntent().getDataString(), tv));
    }

    private int night() {
        return getResources().getColor(R.color.night, getTheme());
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildPage() {
        page = new WebView(this);
        page.setBackgroundColor(night());
        page.setOverScrollMode(View.OVER_SCROLL_NEVER);
        WebSettings settings = page.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setTextZoom(100);
        settings.setUserAgentString(settings.getUserAgentString() + (tv ? " Android TV" : "") + " FamilyGamesApp/" + BuildConfig.VERSION_CODE);
        page.addJavascriptInterface(new Bridge(), "FamilyGamesApp");
        page.setWebViewClient(new Client());
        frame.addView(page, 0, new FrameLayout.LayoutParams(-1, -1));
        page.requestFocus();
    }

    @SuppressWarnings("deprecation")
    private void useWholeScreen() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            WindowManager.LayoutParams window = getWindow().getAttributes();
            window.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            getWindow().setAttributes(window);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            getWindow().setDecorFitsSystemWindows(false);
            WindowInsetsController bars = getWindow().getInsetsController();
            if (bars != null) {
                bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                bars.hide(WindowInsets.Type.systemBars());
            }
            // The page keeps clear of the camera by itself (safe-area); only the keyboard makes it smaller.
            frame.setOnApplyWindowInsetsListener((view, insets) -> {
                view.setPadding(0, 0, 0, insets.getInsets(WindowInsets.Type.ime()).bottom);
                return insets;
            });
        } else {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    @Override
    public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) useWholeScreen();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent.getData() != null) page.loadUrl(address.opened(intent.getDataString(), tv));
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        page.saveState(state);
    }

    @Override
    protected void onPause() {
        page.onPause();  // music and games hold still in the background
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        page.onResume();
    }

    @Override
    protected void onDestroy() {
        frame.removeAllViews();
        page.destroy();
        super.onDestroy();
    }

    /** Back before Android 13; from there on the callback registered in onCreate gets it. */
    @SuppressLint("GestureBackNavigation")
    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        goBack();
    }

    private void goBack() {
        if (offline != null) {
            finish();
        } else if (tv) {
            page.evaluateJavascript(BACK, used -> {
                if (!"true".equals(used)) finish();
            });
        } else if (!address.isHome(page.getUrl(), false) && page.canGoBack()) {
            page.goBack();
        } else if (!address.isHome(page.getUrl(), false)) {
            page.loadUrl(address.home(false));  // came in with an invitation: the other games are one step away
        } else {
            finish();
        }
    }

    private void keepScreenOn(boolean on) {
        if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    private void showOffline() {
        if (offline != null) return;
        float dp = getResources().getDisplayMetrics().density;
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(night());
        box.setPadding((int) (32 * dp), 0, (int) (32 * dp), 0);
        box.setClickable(true);
        box.addView(line(R.string.offline_title, 28));
        box.addView(line(R.string.offline_text, 18));
        Button again = new Button(this);
        again.setText(R.string.offline_again);
        again.setTextSize(18);
        again.setAllCaps(false);
        again.setMinHeight((int) (56 * dp));
        again.setTextColor(night());
        again.setTypeface(Typeface.DEFAULT_BOLD);
        again.setBackground(buttonShape(dp));
        again.setOnClickListener(view -> {
            failed = false;
            page.reload();
        });
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams((int) (220 * dp), -2);
        place.topMargin = (int) (24 * dp);
        box.addView(again, place);
        offline = box;
        frame.addView(box, new FrameLayout.LayoutParams(-1, -1));
        again.requestFocus();
    }

    /** Yellow like the games' buttons, with a white edge while the remote is on it. */
    private StateListDrawable buttonShape(float dp) {
        StateListDrawable looks = new StateListDrawable();
        for (boolean chosen : new boolean[] {true, false}) {
            GradientDrawable shape = new GradientDrawable();
            shape.setColor(0xFFFFD84A);
            shape.setCornerRadius(16 * dp);
            if (chosen) shape.setStroke((int) (3 * dp), Color.WHITE);
            looks.addState(chosen ? new int[] {android.R.attr.state_focused} : new int[0], shape);
        }
        return looks;
    }

    private TextView line(int text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(Color.WHITE);
        view.setGravity(Gravity.CENTER);
        return view;
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (address.isOurs(request.getUrl().toString())) return false;
            // A page elsewhere never gets into the app, nor does it get the app's bridge.
            if (request.isForMainFrame() && "https".equals(request.getUrl().getScheme())) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl()));
                } catch (ActivityNotFoundException e) {
                    return true;  // a TV without a browser
                }
            }
            return true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) fail();
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (request.isForMainFrame() && response.getStatusCode() >= 500) fail();
        }

        private void fail() {
            failed = true;
            showOffline();
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (failed || offline == null) return;
            frame.removeView(offline);
            offline = null;
            page.requestFocus();
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // Out of memory: a new page instead of a crashed app.
            String url = view.getUrl();
            frame.removeView(view);
            view.destroy();
            buildPage();
            page.loadUrl(address.opened(url, tv));
            return true;
        }
    }

    /** What the games may ask of the app; see share and stayAwake in the games' shared kit. */
    private final class Bridge {
        @JavascriptInterface
        public void share(String url, String title) {
            if (!address.isOurs(url)) return;
            Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, url)
                    .putExtra(Intent.EXTRA_TITLE, title);
            runOnUiThread(() -> startActivity(Intent.createChooser(send, getString(R.string.invite))));
        }

        @JavascriptInterface
        public void stayAwake(boolean on) {
            runOnUiThread(() -> keepScreenOn(on));
        }
    }
}
