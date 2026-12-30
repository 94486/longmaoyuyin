package com.local.dingvoice;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * 非语音入口（基础能力框架）：导出的广播接收器，供 adb / Tasker / 自动化脚本 / 其它 App 调用。
 *
 * 例（token 在主界面「安装引导 → 广播令牌」查看，也在 files 里持久化）：
 *   am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
 *        --es token <TOKEN> --es id play_pause
 *   am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
 *        --es token <TOKEN> --es line "volume.delta music 1"
 *   am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
 *        --es token <TOKEN> --es id shutdown --ez confirm true
 *
 * 规则：必须带正确 token；risk != safe 的命令（confirm / dangerous）需额外 --ez confirm true；
 *       结果写入识别日志（CMD [bc] ...）与 logcat（tag=CMD）。
 */
public final class CmdReceiver extends BroadcastReceiver {
    public static final String ACTION = "com.local.dingvoice.CMD";

    @Override
    public void onReceive(Context context, Intent intent) {
        final Context app = context.getApplicationContext();
        final Intent it = intent;
        final PendingResult pr = goAsync();
        new Thread(new Runnable() {
            public void run() {
                try {
                    handle(app, it);
                } catch (Throwable t) {
                    Logs.add("CMD", "[bc] err " + t);
                } finally {
                    try {
                        pr.finish();
                    } catch (Throwable ignored) {
                    }
                }
            }
        }, "dv-cmd-bc").start();
    }

    private static void handle(Context app, Intent it) {
        String tok = it == null ? null : it.getStringExtra("token");
        String want = new Prefs(app).token();
        if (tok == null || !tok.equals(want)) {
            Logs.add("CMD", "[bc] denied: bad token");
            return;
        }
        if (it.getBooleanExtra("status", false)) {
            Logs.add("CMD", "[bc] status: state=" + VoiceService.sState + " engine=" + VoiceService.sEngineReady
                    + " root=" + Root.state + " admin=" + (LockAdmin.active(app) ? 1 : 0));
            return;
        }
        String line = it.getStringExtra("line");
        if (line != null && line.trim().length() > 0) {
            new CommandExecutor(app).executeLine(line.trim(), "bc");
            return;
        }
        String id = it.getStringExtra("id");
        if (id == null || id.trim().length() == 0) {
            Logs.add("CMD", "[bc] nothing to do (need --es id / --es line)");
            return;
        }
        id = id.trim();
        CommandRegistry.Command c = CommandRegistry.get(app).find(id);
        if (c == null) {
            Logs.add("CMD", "[bc] unknown id " + id);
            return;
        }
        if (!"safe".equals(c.risk) && !it.getBooleanExtra("confirm", false)) {
            Logs.add("CMD", "[bc] " + id + " risk=" + c.risk + " denied (need --ez confirm true)");
            return;
        }
        new CommandExecutor(app).execute(id, "bc");
    }
}
