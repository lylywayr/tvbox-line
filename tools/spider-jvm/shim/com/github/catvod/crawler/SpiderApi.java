package com.github.catvod.crawler;
public abstract class SpiderApi {
    public void log(String str) { System.err.println("SpiderApi: " + str); }
    public int getPort() { return 0; }
}
