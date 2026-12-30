package com.local.dingvoice;

import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/** 最近识别日志（环形缓冲，主界面调试页读取）。 */
public final class Logs {
    private static final int MAX = 60;
    private static final ArrayDeque<String> LINES = new ArrayDeque<String>();
    private static final SimpleDateFormat FMT = new SimpleDateFormat("HH:mm:ss.SSS", Locale.US);

    private Logs() {
    }

    public static synchronized void add(String tag, String msg) {
        String line = FMT.format(new Date()) + " [" + tag + "] " + msg;
        LINES.addFirst(line);
        while (LINES.size() > MAX) {
            LINES.removeLast();
        }
        android.util.Log.i("DingVoice", tag + ": " + msg);
    }

    public static synchronized List<String> snapshot() {
        return new ArrayList<String>(LINES);
    }
}
