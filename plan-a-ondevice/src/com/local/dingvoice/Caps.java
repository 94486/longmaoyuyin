package com.local.dingvoice;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.PowerManager;
import android.provider.Settings;

/** 能力 / 权限探测（引导页、状态栏与执行器共用）。 */
public final class Caps {

    private Caps() {
    }

    public static boolean record(Context c) {
        return c.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    public static boolean overlay(Context c) {
        try {
            return Settings.canDrawOverlays(c);
        } catch (Throwable t) {
            return false;
        }
    }

    public static boolean writeSettings(Context c) {
        try {
            return Settings.System.canWrite(c);
        } catch (Throwable t) {
            return false;
        }
    }

    public static boolean batteryOk(Context c) {
        try {
            PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
            return pm != null && pm.isIgnoringBatteryOptimizations(c.getPackageName());
        } catch (Throwable t) {
            return false;
        }
    }

    public static boolean adminActive(Context c) {
        return LockAdmin.active(c);
    }

    /** Root 状态文案：state -1 未检测 / 0 不可用 / 1 可用。 */
    public static String rootText() {
        if (Root.state == 1) return "已授权";
        if (Root.state == 0) return "未授权";
        return "未检测";
    }
}
