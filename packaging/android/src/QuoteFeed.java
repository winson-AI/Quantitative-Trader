package io.github.winsonai.quantflow;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.HttpsURLConnection;

/** No caller-provided headers, cookies, request body or redirects. */
final class QuoteFeed {
    private static final int MAX_BYTES = 4 * 1024 * 1024;

    static byte[] read(String url) throws IOException {
        if (!Policy.quoteAllowed(url)) throw new IOException("Disallowed source");
        HttpsURLConnection connection = (HttpsURLConnection) new URL(url).openConnection();
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(16);
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(6500);
            connection.setReadTimeout(8500);
            connection.setRequestProperty("User-Agent", "QuantFlow/0.1 Android");
            if (url.startsWith(Policy.SINA)) {
                connection.setRequestProperty("Referer", "https://finance.sina.com.cn/");
            }
            if (connection.getResponseCode() != 200 || connection.getContentLengthLong() > MAX_BYTES) {
                throw new IOException("Unavailable quote");
            }
            try (InputStream in = connection.getInputStream()) {
                ByteArrayOutputStream data = new ByteArrayOutputStream();
                byte[] buffer = new byte[16384];
                int count;
                while ((count = in.read(buffer)) != -1) {
                    if (System.nanoTime() > deadline || data.size() + count > MAX_BYTES) {
                        throw new IOException("Quote limit exceeded");
                    }
                    data.write(buffer, 0, count);
                }
                return data.toByteArray();
            }
        } finally {
            connection.disconnect();
        }
    }

    private QuoteFeed() {}
}
