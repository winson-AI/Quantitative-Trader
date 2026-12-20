package io.github.winsonai.quantflow;

/** Standalone JVM tests. No SDK, Android device or network is required. */
public final class PolicyTest {
    private static void check(boolean passes, String message) {
        if (!passes) throw new AssertionError(message);
    }

    public static void main(String[] args) {
        String base = "https://web.ifzq.gtimg.cn/appstock/app/";
        String cn = base + "fqkline/get?param=sh600519,day,,,360,qfq";
        String us = base + "usfqkline/get?param=usAAPL.OQ,day,,,360,qfq";
        String fund = "https://fund.eastmoney.com/pingzhongdata/110022.js";
        for (String url : new String[]{
                cn, cn.replace("sh600519", "sz300750"), us,
                us.replace("AAPL.OQ", "SPY.P"), us.replace("AAPL.OQ", "A.N"),
                Policy.SINA + "IF0", Policy.SINA + "IC0", Policy.SINA + "IM0",
                Policy.SINA + "IH0", fund}) {
            check(Policy.quoteAllowed(url), url);
            check(!Policy.quoteAllowed(url + "&next=https://example.org"), url);
            check(!Policy.quoteAllowed(url.replace("https:", "http:")), url);
        }
        for (String url : new String[]{
                null, "", cn.replace("360", "10000"), us.replace("AAPL", "TOOLONG"),
                us.replace(".OQ", ".SZ"), cn.replace("sh600519", "bj600519"),
                Policy.SINA + "IH01", Policy.SINA + "IH0\n", fund + "#javascript",
                fund.replace("110022", "../110022"), fund.replace(".com", ".com.example.org"),
                fund.replace(".com", ".com@example.org"), fund.replace("https", "file")}) {
            check(!Policy.quoteAllowed(url), url);
        }
        String host = "https://desk.example.org";
        check(host.equals(Policy.serviceOrigin(" HTTPS://DESK.example.org:443/ ")), host);
        check((host + ":8765").equals(Policy.serviceOrigin(host + ":8765/")), host);
        check(Policy.sameOrigin(host, host + "/app?a=1#result"), host);
        check(Policy.sameOrigin(host, host + ":443/app"), host);
        check(!Policy.sameOrigin(host, host + ":444/app"), host);
        check(!Policy.sameOrigin(host, Policy.LOCAL + "/quotes"), host);
        for (String address : new String[]{
                "file:///etc", "content://example.org", "javascript:void(0)", "http://example.org",
                "https://alice@example.org", "https://example.org:65536", "https://example.org:0",
                "https://example.org/path", host + "?key", host + "#value",
                Policy.LOCAL, Policy.LOCAL + ":9000", Policy.LOCAL + ".", "https://bad host"}) {
            check(Policy.serviceOrigin(address) == null, address);
        }
        System.out.println("QuantFlow URL policy checks passed");
    }
}
