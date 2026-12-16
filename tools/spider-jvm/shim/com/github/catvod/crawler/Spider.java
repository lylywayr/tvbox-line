package com.github.catvod.crawler;
import android.content.Context;
import okhttp3.Dns;
import okhttp3.OkHttpClient;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

public abstract class Spider {
    private static OkHttpClient CLIENT;
    public static OkHttpClient client() {
        if (CLIENT == null) {
            CLIENT = new OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .writeTimeout(20, TimeUnit.SECONDS)
                .build();
        }
        return CLIENT;
    }
    public static Dns safeDns() { return Dns.SYSTEM; }
    public String action(String str) { return null; }
    public String categoryContent(String str, String str2, boolean z, HashMap<String, String> map) { return ""; }
    public void destroy() {}
    public String detailContent(List<String> list) { return ""; }
    public String homeContent(boolean z) { return ""; }
    public String homeVideoContent() { return ""; }
    public void init(Context context) {}
    public boolean isVideoFormat(String str) { return false; }
    public String liveContent() { return ""; }
    public boolean manualVideoCheck() { return false; }
    public String playerContent(String str, String str2, List<String> list) { return ""; }
    public Object[] proxyLocal(Map<String, String> map) { return null; }
    public String searchContent(String str, boolean z) { return ""; }
    public void init(Context context, String str) { init(context); }
    public String searchContent(String str, boolean z, String str2) { return ""; }
}
