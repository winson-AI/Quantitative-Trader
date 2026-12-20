package io.github.winsonai.quantflow;

import java.net.URI;
import java.util.Locale;
import java.util.regex.Pattern;

/** Origin checks are shared between navigation and subresource requests. */
final class Policy {
    static final String LOCAL = "https://appassets.androidplatform.net";
    static final String SINA = "https://stock2.finance.sina.com.cn/futures/api/json.php/"
            + "InnerFuturesNewService.getDailyKLine?symbol=";
    private static final String TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/";
    private static final Pattern QUOTE = Pattern.compile(
            Pattern.quote(TENCENT) + "(?:fqkline/get\\?param=(?:sh|sz)[0-9]{6}"
            + "|usfqkline/get\\?param=us[A-Z]{1,6}\\.(?:OQ|N|P)),day,,,360,qfq"
            + "|" + Pattern.quote(SINA) + "I[FHCM]0"
            + "|https://fund\\.eastmoney\\.com/pingzhongdata/[0-9]{6}\\.js");

    static boolean quoteAllowed(String url) {
        return url != null && url.length() <= 180 && QUOTE.matcher(url).matches();
    }

    static String serviceOrigin(String text) {
        try {
            URI uri = URI.create(text.trim());
            String origin = origin(uri);
            String path = uri.getRawPath();
            if (origin == null || uri.getHost().equalsIgnoreCase("appassets.androidplatform.net")
                    || uri.getRawQuery() != null || uri.getRawFragment() != null
                    || !("".equals(path) || "/".equals(path))) return null;
            return origin;
        } catch (IllegalArgumentException invalid) {
            return null;
        }
    }

    static boolean sameOrigin(String origin, String url) {
        try {
            return origin != null && origin.equals(origin(URI.create(url)));
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    private static String origin(URI uri) {
        String host = uri.getHost();
        int port = uri.getPort();
        if (!"https".equalsIgnoreCase(uri.getScheme()) || host == null || host.endsWith(".")
                || host.contains("%") || uri.getRawUserInfo() != null || port == 0 || port > 65535
                || !uri.getRawAuthority().equalsIgnoreCase(host + (port == -1 ? "" : ":" + port))) {
            return null;
        }
        return "https://" + host.toLowerCase(Locale.ROOT)
                + (port == -1 || port == 443 ? "" : ":" + port);
    }

    private Policy() {}
}
