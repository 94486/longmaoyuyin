package com.local.dingvoice;

import android.app.admin.DevicePolicyManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.AudioManager;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.KeyEvent;

import java.util.List;

/**
 * 命令执行器（v2.3 起 = 动作 DSL 解释器 + 能力降级）。
 *
 * 执行流程：id → CommandRegistry(commands.json) → actions（按顺序逐条解释）→ 全成功返回 true。
 * 动作语法（一行一个，第一个词是动词）：
 *   media.key <play_pause|next|prev|stop>
 *   volume.delta <music> <±n>     volume.set <music> <n>
 *   brightness.delta <±n>         brightness.set <n>
 *   app.launch <apps 键 | 包名>   app.launchName <应用名（模糊）>
 *   home
 *   screen.off      （Root 优先；无 Root 降级为设备管理器 lockNow）
 *   screen.wake
 *   power.shutdown / power.reboot  （仅 Root）
 *   beep <ok|err|wake|arm>
 *   listen          （进入聆听窗口）
 *   shell <命令>    （仅 Root，高危）
 *
 * 能力降级：能力不足时动作返回 false 并写日志（CMD），让上层播失败提示音。
 * 除关机确认态（armShutdown / doShutdown）外无状态。
 */
public final class CommandExecutor {
    /** 关机确认窗口：给用户留足反应 + 说话时间（比 v1.2 的 6s 多 2s）。 */
    public static final long CONFIRM_WINDOW_MS = 8000;

    private final Context ctx;
    private final AudioManager am;
    private final CommandRegistry reg;
    private final DevicePolicyManager dpm;
    private long confirmDeadline;

    public CommandExecutor(Context c) {
        ctx = c.getApplicationContext();
        am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        reg = CommandRegistry.get(ctx);
        dpm = (DevicePolicyManager) ctx.getSystemService(Context.DEVICE_POLICY_SERVICE);
    }

    public long confirmDeadline() {
        return confirmDeadline;
    }

    public void armShutdown() {
        confirmDeadline = SystemClock.uptimeMillis() + CONFIRM_WINDOW_MS;
    }

    public void clearConfirm() {
        confirmDeadline = 0;
    }

    public boolean isConfirmActive() {
        return confirmDeadline > 0 && SystemClock.uptimeMillis() <= confirmDeadline;
    }

    /** 执行确认关机（调用前已校验窗口）。返回是否真正执行成功（无 Root 时为 false）。 */
    public boolean doShutdown() {
        confirmDeadline = 0;
        return run("shutdown", "voice");
    }

    /** 执行普通命令（语音链路入口，保持 v2.2 签名）。 */
    public boolean execute(String id) {
        return run(id, "voice");
    }

    /** 执行普通命令（指定来源，写日志用：voice / bc ...）。 */
    public boolean execute(String id, String src) {
        return run(id, src);
    }

    private boolean run(String id, String src) {
        CommandRegistry.Command c = reg.find(id);
        if (c == null) {
            Logs.add("CMD", "[" + src + "] unknown id " + id);
            return false;
        }
        if (c.actions.isEmpty()) {
            Logs.add("CMD", "[" + src + "] " + id + ": no actions (flow id)");
            return false;
        }
        boolean all = true;
        for (String line : c.actions) {
            if (!execLine(line, src, id)) {
                all = false;
                break;
            }
        }
        Logs.add("CMD", "[" + src + "] " + id + " -> " + (all ? "ok" : "fail"));
        return all;
    }

    /** 直接执行一行 DSL（广播入口 / 调试用）。 */
    public boolean executeLine(String line, String src) {
        boolean ok = execLine(line, src, "line");
        Logs.add("CMD", "[" + src + "] line \"" + line + "\" -> " + (ok ? "ok" : "fail"));
        return ok;
    }

    // ------------------------------------------------------------------ DSL

    private boolean execLine(String line, String src, String owner) {
        if (line == null) return false;
        String[] t = line.trim().split("\\s+", 2);
        String verb = t[0];
        String arg = t.length > 1 ? t[1].trim() : "";
        try {
            if ("media.key".equals(verb)) {
                return mediaKey(arg);
            } else if ("volume.delta".equals(verb)) {
                String[] a = arg.split("\\s+");
                if (a.length < 2) return false;
                return volumeDelta(streamOf(a[0]), Integer.parseInt(a[1]));
            } else if ("volume.set".equals(verb)) {
                String[] a = arg.split("\\s+");
                if (a.length < 2) return false;
                return volumeSet(streamOf(a[0]), Integer.parseInt(a[1]));
            } else if ("brightness.delta".equals(verb)) {
                return setBrightnessDelta(Integer.parseInt(arg));
            } else if ("brightness.set".equals(verb)) {
                return setBrightnessAbs(Integer.parseInt(arg));
            } else if ("app.launch".equals(verb)) {
                return appLaunch(arg);
            } else if ("app.launchName".equals(verb)) {
                return launchByName(arg);
            } else if ("home".equals(verb)) {
                return goHome();
            } else if ("screen.off".equals(verb)) {
                return screenOff();
            } else if ("screen.wake".equals(verb)) {
                return screenWake();
            } else if ("power.shutdown".equals(verb)) {
                return powerOff("reboot -p || svc power shutdown");
            } else if ("power.reboot".equals(verb)) {
                return powerOff("svc power reboot || reboot");
            } else if ("beep".equals(verb)) {
                if ("ok".equals(arg)) Beep.ok();
                else if ("err".equals(arg)) Beep.err();
                else if ("wake".equals(arg)) Beep.wake();
                else if ("arm".equals(arg) || "confirm".equals(arg)) Beep.confirmArm();
                else return false;
                return true;
            } else if ("listen".equals(verb)) {
                VoiceService.sendAction(ctx, VoiceService.ACTION_TAP);
                return true;
            } else if ("shell".equals(verb)) {
                if (Root.state == Root.DENIED) {
                    Logs.add("CMD", owner + " shell denied (no root)");
                    return false;
                }
                boolean ok = Root.execSync(arg, 8000);
                Logs.add("CMD", owner + " shell \"" + arg + "\" -> " + (ok ? "ok" : "fail"));
                return ok;
            }
        } catch (Throwable e) {
            Logs.add("CMD", owner + " \"" + line + "\" exception " + e);
            return false;
        }
        Logs.add("CMD", owner + " unknown verb \"" + verb + "\"");
        return false;
    }

    // ------------------------------------------------------------------ actions

    private int streamOf(String name) {
        if ("ring".equals(name)) return AudioManager.STREAM_RING;
        if ("alarm".equals(name)) return AudioManager.STREAM_ALARM;
        if ("system".equals(name)) return AudioManager.STREAM_SYSTEM;
        return AudioManager.STREAM_MUSIC;
    }

    private boolean mediaKey(String name) {
        int code;
        if ("play_pause".equals(name)) code = KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE;
        else if ("next".equals(name)) code = KeyEvent.KEYCODE_MEDIA_NEXT;
        else if ("prev".equals(name)) code = KeyEvent.KEYCODE_MEDIA_PREVIOUS;
        else if ("stop".equals(name)) code = KeyEvent.KEYCODE_MEDIA_STOP;
        else return false;
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, code));
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, code));
        return true;
    }

    private boolean volumeDelta(int stream, int delta) {
        if (delta == 0) return true;
        int dir = delta > 0 ? AudioManager.ADJUST_RAISE : AudioManager.ADJUST_LOWER;
        int n = Math.min(Math.abs(delta), 30);
        for (int i = 0; i < n; i++) am.adjustStreamVolume(stream, dir, 0);
        Logs.add("CMD", "vol -> " + am.getStreamVolume(stream) + "/" + am.getStreamMaxVolume(stream));
        return true;
    }

    private boolean volumeSet(int stream, int v) {
        int max = am.getStreamMaxVolume(stream);
        int target = Math.max(0, Math.min(max, v));
        am.setStreamVolume(stream, target, 0);
        Logs.add("CMD", "vol -> " + am.getStreamVolume(stream) + "/" + max);
        return true;
    }

    private boolean setBrightnessDelta(int delta) {
        if (!Settings.System.canWrite(ctx)) {
            Logs.add("CMD", "brightness: 需要「修改系统设置」权限（WRITE_SETTINGS）");
            return false;
        }
        int cur = Settings.System.getInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
        return setBrightnessAbs(cur + delta);
    }

    private boolean setBrightnessAbs(int v) {
        if (!Settings.System.canWrite(ctx)) {
            Logs.add("CMD", "brightness: 需要「修改系统设置」权限（WRITE_SETTINGS）");
            return false;
        }
        try {
            int cur = Settings.System.getInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
            int val = Math.max(10, Math.min(255, v));
            Settings.System.putInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE,
                    Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL);
            boolean ok = Settings.System.putInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, val);
            int back = Settings.System.getInt(ctx.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, -1);
            Logs.add("CMD", "brightness " + cur + " -> " + val + " (read " + back + ") " + (ok ? "ok" : "fail"));
            return ok;
        } catch (Throwable t) {
            Logs.add("CMD", "brightness exception " + t);
            return false;
        }
    }

    private boolean appLaunch(String key) {
        CommandRegistry.AppRef ref = reg.apps.get(key);
        if (ref != null) {
            if (ref.pkg != null && ref.pkg.length() > 0 && launchPkg(ref.pkg, key)) return true;
            if (ref.name != null && ref.name.length() > 0) return launchByName(ref.name);
            return false;
        }
        // 不在 apps 表里：当作包名尝试，失败再按名称模糊匹配
        if (launchPkg(key, key)) return true;
        return launchByName(key);
    }

    private boolean launchPkg(String pkg, String label) {
        try {
            Intent it = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
            if (it == null) {
                Logs.add("CMD", "launch " + label + " (" + pkg + "): not installed");
                return false;
            }
            it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(it);
            Logs.add("CMD", "launch " + label + " (" + pkg + ")");
            return true;
        } catch (Throwable t) {
            Logs.add("CMD", "launch " + label + " (" + pkg + ") fail " + t);
            return false;
        }
    }

    /** 按应用显示名模糊匹配已安装的桌面应用（精确优先，其次包含）。 */
    private boolean launchByName(String name) {
        try {
            PackageManager pm = ctx.getPackageManager();
            Intent main = new Intent(Intent.ACTION_MAIN, null);
            main.addCategory(Intent.CATEGORY_LAUNCHER);
            List<ResolveInfo> list = pm.queryIntentActivities(main, 0);
            if (list == null) return false;
            ResolveInfo exact = null, part = null;
            for (int i = 0; i < list.size(); i++) {
                ResolveInfo ri = list.get(i);
                CharSequence lb = ri.loadLabel(pm);
                String label = lb == null ? "" : lb.toString().trim();
                if (label.length() == 0) continue;
                if (label.equalsIgnoreCase(name)) {
                    exact = ri;
                    break;
                }
                if (part == null && (label.contains(name) || name.contains(label))) part = ri;
            }
            ResolveInfo pick = exact != null ? exact : part;
            if (pick == null || pick.activityInfo == null) {
                Logs.add("CMD", "launchName " + name + ": no match");
                return false;
            }
            return launchPkg(pick.activityInfo.packageName, name);
        } catch (Throwable t) {
            Logs.add("CMD", "launchName " + name + " fail " + t);
            return false;
        }
    }

    private boolean goHome() {
        try {
            Intent it = new Intent(Intent.ACTION_MAIN);
            it.addCategory(Intent.CATEGORY_HOME);
            it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(it);
            return true;
        } catch (Throwable t) {
            Logs.add("CMD", "home intent fail " + t + ", fallback keyevent");
            return Root.execSync("input keyevent 3", 3000);
        }
    }

    /** 息屏：Root 优先（keyevent 26）；无 Root 降级为设备管理器 lockNow()。 */
    private boolean screenOff() {
        if (Root.granted()) {
            return Root.execSync("input keyevent 26", 3000);
        }
        if (LockAdmin.active(ctx) && dpm != null) {
            try {
                dpm.lockNow();
                Logs.add("CMD", "screen.off -> lockNow (device admin)");
                return true;
            } catch (Throwable t) {
                Logs.add("CMD", "lockNow fail " + t);
            }
        }
        if (Root.state == Root.UNKNOWN) {
            if (Root.execSync("input keyevent 26", 3000)) return true;
        }
        Logs.add("CMD", "screen.off: 需要 Root 或先激活「设备管理器」（安装引导）");
        return false;
    }

    private boolean screenWake() {
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return false;
            if (pm.isInteractive()) return true;
            PowerManager.WakeLock wl = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                    | PowerManager.ACQUIRE_CAUSES_WAKEUP | PowerManager.ON_AFTER_RELEASE, "dv:screen");
            wl.acquire(2500);
            Logs.add("CMD", "screen.wake by wakelock");
            return true;
        } catch (Throwable t) {
            Logs.add("CMD", "screen.wake fail " + t);
            return false;
        }
    }

    private boolean powerOff(String cmd) {
        if (Root.state == Root.DENIED) {
            Logs.add("CMD", "power: 需要 Root（未授权）");
            return false;
        }
        boolean ok = Root.execSync(cmd, 6000);
        if (!ok) Logs.add("CMD", "power: 失败（需要 Root / 系统签名）");
        return ok;
    }
}
