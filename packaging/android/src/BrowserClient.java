package io.github.winsonai.quantflow;

import android.content.res.AssetManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;

/** A WebView has exactly one immutable origin for its lifetime. */
final class BrowserClient extends WebViewClient {
    private static final String POLICY = "default-src 'none'; script-src 'unsafe-inline'; "
            + "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
            + "base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
    private final MainActivity screen;
    private final AssetManager assets;
    private final String origin;
    private final boolean local;

    BrowserClient(MainActivity screen, String origin) {
        this.screen = screen;
        this.assets = screen.getAssets();
        this.origin = origin;
        this.local = Policy.LOCAL.equals(origin);
    }

    private boolean canNavigate(Uri uri) {
        return Policy.sameOrigin(origin, uri.toString())
                && (!local || "/index.html".equals(uri.getEncodedPath()) && uri.getQuery() == null);
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        if (request.isForMainFrame() && canNavigate(request.getUrl())) return false;
        if (request.isForMainFrame() && request.hasGesture()) {
            Toast.makeText(screen, R.string.external, Toast.LENGTH_SHORT).show();
        }
        return true;
    }

    @Override
    public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        Uri uri = request.getUrl();
        if (!Policy.sameOrigin(origin, uri.toString())) return denied();
        // A user-selected HTTPS server never receives the embedded site's native handlers.
        if (!local) return null;
        if (!"GET".equals(request.getMethod())) return denied();
        try {
            if (request.isForMainFrame() && canNavigate(uri)) {
                return response(200, "text/html", assets.open("index.html"));
            }
            if (!request.isForMainFrame() && "/quotes".equals(uri.getEncodedPath())
                    && uri.getQueryParameterNames().size() == 1
                    && uri.getQueryParameters("url").size() == 1) {
                String url = uri.getQueryParameter("url");
                if (Policy.quoteAllowed(url)) {
                    // Scripts from fund providers are data only. Never execute them in the app.
                    return response(200, "text/plain", new ByteArrayInputStream(QuoteFeed.read(url)));
                }
            }
        } catch (IOException unavailable) {
            return response(502, "text/plain", new ByteArrayInputStream(new byte[0]));
        }
        return denied();
    }

    private static WebResourceResponse denied() {
        return response(403, "text/plain", new ByteArrayInputStream(new byte[0]));
    }

    private static WebResourceResponse response(int status, String type, InputStream stream) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("Content-Security-Policy", POLICY);
        headers.put("X-Content-Type-Options", "nosniff");
        headers.put("Cross-Origin-Resource-Policy", "same-origin");
        return new WebResourceResponse(type, "UTF-8", status, status == 200 ? "OK" : "Denied",
                headers, stream);
    }

    @Override
    public void onPageStarted(WebView view, String url, Bitmap favicon) {
        if (!canNavigate(Uri.parse(url))) {
            view.stopLoading();
            screen.loadFailed(view);
        }
    }

    @Override
    public void onPageFinished(WebView view, String url) {
        screen.loadFinished(view);
    }

    @Override
    public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
        if (request.isForMainFrame()) screen.loadFailed(view);
    }

    @Override
    public void onReceivedHttpError(WebView view, WebResourceRequest request,
                                    WebResourceResponse response) {
        if (request.isForMainFrame()) screen.loadFailed(view);
    }
}
