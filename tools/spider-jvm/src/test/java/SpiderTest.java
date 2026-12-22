import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;
import org.robolectric.RuntimeEnvironment;
import java.io.*;
import java.lang.reflect.*;
import java.net.*;
import java.util.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 30, manifest = Config.NONE)
public class SpiderTest {
  @Test public void testAll() throws Exception {
    Object app = RuntimeEnvironment.getApplication();
    // GH runner 上 Robolectric 会把 Conscrypt 设成顶层 SSL provider，而蜘蛛代码用的 JDK 套件名它不认 → 踢掉它用 SunJSSE
    StringBuilder pv = new StringBuilder();
    for (java.security.Provider p : java.security.Security.getProviders()) pv.append(p.getName()).append(",");
    System.out.println("PROVIDERS " + pv);
    try { while (java.security.Security.getProvider("Conscrypt") != null) java.security.Security.removeProvider("Conscrypt"); } catch (Exception ex) {}
    try { System.out.println("AFTER-PROVIDERS " + java.security.Security.getProviders()[0].getName() + " / default-ssl=" + javax.net.ssl.SSLSocketFactory.getDefault()); } catch (Throwable t) { System.out.println("AFTER-PROVIDERS err " + t); }
    File libsDir2 = new File("/home/" + System.getProperty("user.name") + "/spider-jvm-test/libs");
    List<URL> urls = new ArrayList<>();
    urls.add(new File("/tmp/sp/spider-jvm.jar").toURI().toURL());
    urls.add(new File(libsDir2, "shim.jar").toURI().toURL());
    for (int k = 1; k <= 4; k++) { File jf = new File("/tmp/sp/jar" + k + "-jvm.jar"); if (jf.exists()) urls.add(jf.toURI().toURL()); }
    if (libsDir2.isDirectory()) for (File f : libsDir2.listFiles()) if (f.getName().endsWith(".jar") && !f.getName().contains("monitor") && !f.getName().equals("shim.jar")) urls.add(f.toURI().toURL());
    URLClassLoader cl = new URLClassLoader(urls.toArray(new URL[0]), getClass().getClassLoader());
    Class<?> ctxCls = Class.forName("android.content.Context");
    Class<?> initCls = cl.loadClass("com.github.catvod.spider.Init");
    initCls.getMethod("init", ctxCls).invoke(null, app);
    String json = new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("/tmp/sp/main.json")), java.nio.charset.StandardCharsets.UTF_8);
    org.json.JSONObject root = new org.json.JSONObject(json);
    org.json.JSONArray sites = root.getJSONArray("sites");
    org.json.JSONArray out = new org.json.JSONArray();
    int ok = 0, total = 0, dbgCount = 0;
    for (int i = 0; i < sites.length(); i++) {
      org.json.JSONObject s = sites.getJSONObject(i);
      String api = s.optString("api", "");
      if (!api.startsWith("csp_")) continue;
      total++;
      String clsName = "com.github.catvod.spider." + api.substring(4);
      Object ex = s.opt("ext");
      String ext = ex == null || ex == org.json.JSONObject.NULL ? "" : String.valueOf(ex);
      long t0 = System.currentTimeMillis();
      org.json.JSONObject r = new org.json.JSONObject();
      r.put("name", s.optString("name")); r.put("api", api);
      try {
        Class<?> c = cl.loadClass(clsName);
        Object o = c.getDeclaredConstructor().newInstance();
        c.getMethod("init", ctxCls, String.class).invoke(o, app, ext);
        String res = (String) c.getMethod("homeContent", boolean.class).invoke(o, false);
        boolean good = res != null && res.length() > 20 && (res.contains("list") || res.contains("class") || res.contains("url"));
        r.put("ok", good); r.put("len", res == null ? -1 : res.length());
        if (good) ok++;
        // 体检加深：抽第一个分类看 categoryContent 列表是否非空（只记录 deep，不影响 ok）
        if (good) {
          try {
            org.json.JSONObject jo = new org.json.JSONObject(res);
            org.json.JSONArray clz = jo.optJSONArray("class");
            if (clz != null && clz.length() > 0) {
              org.json.JSONObject first = clz.optJSONObject(0);
              String tid = first == null ? null : first.optString("type_id", null);
              if (tid != null && tid.length() > 0) {
                Object catRes = c.getMethod("categoryContent", String.class, String.class, boolean.class, java.util.HashMap.class)
                    .invoke(o, tid, "1", false, new java.util.HashMap<String, String>());
                String cs = (String) catRes;
                boolean deep = cs != null && cs.length() > 20 && cs.contains("list");
                r.put("deep", deep);
                if (cs != null && cs.length() > 200000) cs = cs.substring(0, 200000);
              } else { r.put("deep", org.json.JSONObject.NULL); }
            } else { r.put("deep", org.json.JSONObject.NULL); }
          } catch (Throwable de) {
            r.put("deep", false);
          }
        }
      } catch (Throwable e) {
        Throwable cause = (e instanceof java.lang.reflect.InvocationTargetException && e.getCause() != null) ? e.getCause() : e;
        r.put("ok", false); r.put("err", String.valueOf(cause));
        if (dbgCount++ < 4) {
          System.out.println("DBG " + s.optString("name") + " -> " + cause);
          StackTraceElement[] st = cause.getStackTrace();
          for (int k = 0; k < Math.min(8, st.length); k++) System.out.println("    at " + st[k]);
        }
      }
      r.put("ms", System.currentTimeMillis() - t0);
      out.put(r);
      System.out.println("R " + r.optString("name") + " | " + clsName + " | ok=" + r.optBoolean("ok") + " len=" + r.opt("len") + " ms=" + r.opt("ms") + " " + r.optString("err", ""));
    }
    java.nio.file.Files.write(java.nio.file.Paths.get("/tmp/sp/csp_report.json"), out.toString(1).getBytes(java.nio.charset.StandardCharsets.UTF_8));
    System.out.println("SUMMARY ok=" + ok + "/" + total);
  }

  @Test public void testBatch() throws Exception {
    Object app = RuntimeEnvironment.getApplication();
    List<URL> urls = new ArrayList<>();
    urls.add(new File("/tmp/sp/spider-jvm.jar").toURI().toURL());
    for (int k = 1; k <= 4; k++) { File jf = new File("/tmp/sp/jar" + k + "-jvm.jar"); if (jf.exists()) urls.add(jf.toURI().toURL()); }
    File libsDir = new File("/home/" + System.getProperty("user.name") + "/spider-jvm-test/libs");
    if (libsDir.isDirectory()) for (File f : libsDir.listFiles()) if (f.getName().endsWith(".jar") && !f.getName().contains("monitor")) urls.add(f.toURI().toURL());
    URLClassLoader cl = new URLClassLoader(urls.toArray(new URL[0]), getClass().getClassLoader());
    Class<?> ctxCls = Class.forName("android.content.Context");
    Class<?> initCls = cl.loadClass("com.github.catvod.spider.Init");
    initCls.getMethod("init", ctxCls).invoke(null, app);
    String json = new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("/tmp/sp/main.json")), java.nio.charset.StandardCharsets.UTF_8);
    org.json.JSONObject root = new org.json.JSONObject(json);
    org.json.JSONArray sites = root.getJSONArray("sites");
    int n = 0;
    for (int i = 0; i < sites.length(); i++) {
      org.json.JSONObject s = sites.getJSONObject(i);
      String api = s.optString("api", "");
      if (!api.startsWith("csp_")) continue;
      String clsName = "com.github.catvod.spider." + api.substring(4);
      Object ex = s.opt("ext");
      String ext = ex == null || ex == org.json.JSONObject.NULL ? "" : String.valueOf(ex);
      long t = System.currentTimeMillis();
      try {
        Class<?> c = cl.loadClass(clsName);
        Object o = c.getDeclaredConstructor().newInstance();
        c.getMethod("init", ctxCls, String.class).invoke(o, app, ext);
        String res = (String) c.getMethod("homeContent", boolean.class).invoke(o, false);
        System.out.println("OK  " + s.optString("name") + " cls=" + clsName + " len=" + (res == null ? -1 : res.length()) + " ms=" + (System.currentTimeMillis() - t));
      } catch (Throwable e) {
        System.out.println("ERR " + s.optString("name") + " cls=" + clsName + " " + e);
      }
      if (++n >= 6) break;
    }
  }

  @Test public void testOne() throws Exception {
    Object app = RuntimeEnvironment.getApplication();
    System.out.println("APP " + app);
    List<URL> urls = new ArrayList<>();
    urls.add(new File("/tmp/sp/spider-jvm.jar").toURI().toURL());
    for (int k = 1; k <= 4; k++) { File jf = new File("/tmp/sp/jar" + k + "-jvm.jar"); if (jf.exists()) urls.add(jf.toURI().toURL()); }
    File libsDir = new File("/home/" + System.getProperty("user.name") + "/spider-jvm-test/libs");
    if (libsDir.isDirectory()) for (File f : libsDir.listFiles()) if (f.getName().endsWith(".jar") && !f.getName().contains("monitor")) urls.add(f.toURI().toURL());
    // app-jvm.jar removed (dex2jar-verified error in com.androidx.*)
    URLClassLoader cl = new URLClassLoader(urls.toArray(new URL[0]), getClass().getClassLoader());
    Class<?> initCls = cl.loadClass("com.github.catvod.spider.Init");
    Class<?> ctxCls = Class.forName("android.content.Context");
    initCls.getMethod("init", ctxCls).invoke(null, app);
    System.out.println("INIT called");
    Class<?> cls = cl.loadClass("com.github.catvod.spider.Douban");
    Object o = cls.getDeclaredConstructor().newInstance();
    cls.getMethod("init", ctxCls, String.class).invoke(o, app, "");
    long t = System.currentTimeMillis();
    String home = (String) cls.getMethod("homeContent", boolean.class).invoke(o, false);
    System.out.println("HOME len=" + (home == null ? -1 : home.length()) + " in " + (System.currentTimeMillis()-t) + "ms");
    if (home != null) System.out.println(home.substring(0, Math.min(300, home.length())));
  }
}
