package com.local.dingvoice;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.app.admin.DevicePolicyManager;

/**
 * 设备管理器（非 root 设备的息屏替代）：只需 force-lock 策略。
 * 激活：设置 → 安全 → 设备管理器（或引导页按钮）；执行：DevicePolicyManager.lockNow()。
 */
public final class LockAdmin extends android.app.admin.DeviceAdminReceiver {

    public static ComponentName cn(Context c) {
        return new ComponentName(c.getApplicationContext(), LockAdmin.class);
    }

    public static boolean active(Context c) {
        try {
            DevicePolicyManager d = (DevicePolicyManager) c.getApplicationContext()
                    .getSystemService(Context.DEVICE_POLICY_SERVICE);
            return d != null && d.isAdminActive(cn(c));
        } catch (Throwable t) {
            return false;
        }
    }

    /** 打开系统的「激活设备管理器」确认页。 */
    public static void requestActivate(Context c) {
        try {
            Intent it = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN);
            it.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, cn(c));
            it.putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                    "用于无 root 时的「息屏」指令（仅申请立即锁屏 force-lock 权限）");
            it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            c.startActivity(it);
        } catch (Throwable t) {
            Logs.add("CMD", "admin request fail " + t);
        }
    }

    public static void deactivate(Context c) {
        try {
            DevicePolicyManager d = (DevicePolicyManager) c.getApplicationContext()
                    .getSystemService(Context.DEVICE_POLICY_SERVICE);
            if (d != null) d.removeActiveAdmin(cn(c));
        } catch (Throwable t) {
            Logs.add("CMD", "admin remove fail " + t);
        }
    }
}
