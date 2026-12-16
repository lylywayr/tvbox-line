package com.github.catvod.crawler;
public class SpiderDebug {
    public static String ec(int i) { return ""; }
    public static void log(Throwable th) { System.err.println("SpiderLog: " + (th == null ? "null" : th.toString())); }
    public static void log(String str) { System.err.println("SpiderLog: " + str); }
}
