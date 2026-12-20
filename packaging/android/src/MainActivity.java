package io.github.winsonai.quantflow;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.ServiceWorkerController;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = 0xff08151b;
    private static final int ACCENT = 0xff32dfb5;
    private SharedPreferences prefs;
    private FrameLayout content;
    private TextView mode;
    private ProgressBar progress;
    private WebView browser;
    private String current;
    private boolean failed;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        WebView.setWebContentsDebuggingEnabled(false);
        ServiceWorkerController.getInstance().getServiceWorkerWebSettings().setBlockNetworkLoads(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BACKGROUND);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        mode = new TextView(this);
        mode.setTextSize(13);
        mode.setTextColor(0xffb3c9d2);
        mode.setPadding(dp(16), 0, 0, 0);
        mode.setSingleLine(true);
        mode.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        bar.addView(mode, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1));
        bar.addView(action(R.string.switch_service, this::chooseService));
        root.addView(bar, MATCH_PARENT, WRAP_CONTENT);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setIndeterminate(true);
        root.addView(progress, MATCH_PARENT, dp(2));
        content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        setContentView(root);

        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
        }
        String service = Policy.serviceOrigin(prefs.getString("service", ""));
        open(prefs.getBoolean("online", false) && service != null ? service : Policy.LOCAL);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private Button action(int title, Runnable onClick) {
        Button button = new Button(this, null, android.R.attr.borderlessButtonStyle);
        button.setText(title);
        button.setTextSize(14);
        button.setTextColor(ACCENT);
        button.setOnClickListener(v -> onClick.run());
        return button;
    }

    private void chooseService() {
        EditText address = new EditText(this);
        address.setSingleLine(true);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        address.setHint("https://example.org");
        address.setText(prefs.getString("service", ""));
        address.setSelectAllOnFocus(true);
        LinearLayout field = new LinearLayout(this);
        field.setPadding(dp(20), dp(8), dp(20), 0);
        field.addView(address, MATCH_PARENT, WRAP_CONTENT);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle(R.string.choose_workspace)
                .setMessage(R.string.instructions)
                .setView(field)
                .setNegativeButton(R.string.cancel, null)
                .setNeutralButton(R.string.use_local, (d, id) -> switchTo(Policy.LOCAL))
                .setPositiveButton(R.string.connect, null)
                .show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String origin = Policy.serviceOrigin(address.getText().toString());
            if (origin == null) {
                address.setError(getString(R.string.invalid));
                return;
            }
            dialog.dismiss();
            switchTo(origin);
        });
    }

    private void switchTo(String origin) {
        boolean local = Policy.LOCAL.equals(origin);
        SharedPreferences.Editor editor = prefs.edit().putBoolean("online", !local);
        if (!local) editor.putString("service", origin);
        editor.apply();
        if (!origin.equals(current) || failed) open(origin);
    }

    private void open(String origin) {
        closePage();
        current = origin;
        boolean local = Policy.LOCAL.equals(origin);
        mode.setText(local ? getString(R.string.local) : origin);
        failed = false;
        progress.setVisibility(View.VISIBLE);
        browser = new WebView(this);
        browser.setBackgroundColor(BACKGROUND);
        browser.setWebViewClient(new BrowserClient(this, origin));
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser, false);
        WebSettings settings = browser.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setGeolocationEnabled(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setSupportMultipleWindows(true);
        settings.setSupportZoom(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        content.addView(browser, MATCH_PARENT, MATCH_PARENT);
        browser.loadUrl(origin + (local ? "/index.html" : "/"));
    }

    void loadFinished(WebView view) {
        if (browser == view) progress.setVisibility(View.INVISIBLE);
    }

    void loadFailed(WebView view) {
        if (view != browser || failed) return;
        failed = true;
        progress.setVisibility(View.INVISIBLE);
        browser.setVisibility(View.GONE);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        panel.setPadding(dp(24), 0, dp(24), 0);
        TextView message = new TextView(this);
        message.setGravity(Gravity.CENTER);
        boolean local = Policy.LOCAL.equals(current);
        message.setText(local ? R.string.local_error : R.string.service_error);
        panel.addView(message);
        panel.addView(action(R.string.retry, () -> open(current)));
        if (!local) panel.addView(action(R.string.back_local, () -> switchTo(Policy.LOCAL)));
        content.addView(panel, MATCH_PARENT, MATCH_PARENT);
    }

    private void back() {
        if (!failed && browser.canGoBack()) browser.goBack();
        else if (!Policy.LOCAL.equals(current)) switchTo(Policy.LOCAL);
        else finish();
    }

    @Override
    public void onBackPressed() {
        back();
    }

    private void closePage() {
        WebView old = browser;
        browser = null;
        content.removeAllViews();
        if (old != null) {
            old.stopLoading();
            old.destroy();
        }
    }

    @Override
    protected void onDestroy() {
        closePage();
        super.onDestroy();
    }
}
