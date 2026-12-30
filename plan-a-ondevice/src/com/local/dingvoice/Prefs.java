package com.local.dingvoice;

import android.content.Context;
import android.content.SharedPreferences;

/** 轻量配置存储。 */
public final class Prefs {
    private static final String NAME = "dv";
    private final SharedPreferences sp;

    public Prefs(Context c) {
        sp = c.getApplicationContext().getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    public boolean wakeEnabled() {
        return sp.getBoolean("wake", true);
    }

    public void setWakeEnabled(boolean v) {
        sp.edit().putBoolean("wake", v).apply();
    }

    public boolean floatEnabled() {
        return sp.getBoolean("floater", true);
    }

    public void setFloatEnabled(boolean v) {
        sp.edit().putBoolean("floater", v).apply();
    }

    public float threshold() {
        return sp.getFloat("thr", 0.25f);
    }

    public void setThreshold(float v) {
        sp.edit().putFloat("thr", v).apply();
    }

    public float score() {
        return sp.getFloat("score", 1.0f);
    }

    public void setScore(float v) {
        sp.edit().putFloat("score", v).apply();
    }

    public void setLastHit(String id, long atMs) {
        sp.edit().putString("last_id", id).putLong("last_at", atMs).apply();
    }

    public String lastHitId() {
        return sp.getString("last_id", "");
    }

    public long lastHitAt() {
        return sp.getLong("last_at", 0L);
    }

    /** 悬浮球位置；返回 null 表示尚未保存过。 */
    public int[] ballPos() {
        int x = sp.getInt("ball_x", Integer.MIN_VALUE);
        int y = sp.getInt("ball_y", Integer.MIN_VALUE);
        if (x == Integer.MIN_VALUE || y == Integer.MIN_VALUE) return null;
        return new int[]{x, y};
    }

    public void setBallPos(int x, int y) {
        sp.edit().putInt("ball_x", x).putInt("ball_y", y).apply();
    }

    /** 非语音入口（广播）令牌：首次读取时随机生成 8 位十六进制并持久化。 */
    public String token() {
        String t = sp.getString("token", "");
        if (t == null || t.length() == 0) {
            byte[] b = new byte[4];
            new java.security.SecureRandom().nextBytes(b);
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < b.length; i++) sb.append(String.format("%02x", b[i] & 0xff));
            t = sb.toString();
            sp.edit().putString("token", t).apply();
        }
        return t;
    }

    public void setToken(String t) {
        sp.edit().putString("token", t).apply();
    }
}
