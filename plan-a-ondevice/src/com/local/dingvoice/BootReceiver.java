package com.local.dingvoice;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 开机自启：按配置拉起前台服务。 */
public final class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {
        if (intent == null || !Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) return;
        Prefs p = new Prefs(ctx);
        if (p.wakeEnabled() || p.floatEnabled()) {
            Logs.add("BOOT", "start voice service");
            VoiceService.sendAction(ctx, VoiceService.ACTION_PING);
        }
    }
}
