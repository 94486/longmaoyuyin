package com.local.dingvoice;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;

import java.io.File;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.Locale;

/**
 * 常驻前台服务：音频线程 + KWS 引擎 + 状态机（IDLE / LISTEN / CONFIRM）。
 *
 * 状态机：
 *   IDLE   —— 只认 wake（龙猫龙猫）；其他命中丢弃（仅记日志）
 *   LISTEN —— 8 秒命令窗口，命令词生效，"关机" 进入 CONFIRM
 *   CONFIRM—— 8 秒内说 "确认关机 / 确认 / 确定" 或再说一次 "关机" 均确认；其他任何词取消
 * 点悬浮球：直接进入 LISTEN（再点取消）。
 */
public final class VoiceService extends Service {
    public static final int ST_IDLE = 0;
    public static final int ST_LISTEN = 1;
    public static final int ST_CONFIRM = 2;
    public static final long LISTEN_WINDOW_MS = 8000;
    /** 说完话自动延窗：检测到人声时把截止时间推到 now+1.2s，总上限 16s。 */
    public static final long LISTEN_MAX_MS = 16000;
    public static final long LISTEN_EXTEND_MS = 1200;
    /** v2.5 沉默提示：LISTEN 窗口内一直没检测到人声，到 4.0 s 先播很轻的「还在吗」提示（对应原厂 SILENCE_PROMPT）。 */
    public static final long LISTEN_PROMPT_MS = 4000;
    /** v2.5 oneshot：唤醒命中后把最近 500 ms（AGC 后）音频回溯重放给 KWS（对应原厂 oneshot_time=0.5 / kws_cache_time=1.0）。 */
    public static final int ONESHOT_REPLAY_MS = 500;
    /** v2.5：唤醒音播放窗口（最长 wake2 420 ms）内不把麦克风收到的提示音回响当成「人声」，
     *  否则会误亮「正在听」脉冲环并让沉默提示永远不触发。 */
    public static final long WAKE_GUARD_MS = 450;
    /** 语音活动判定下限（自适应：max(此值, 跟踪底噪 + SPEECH_MARGIN_DB)）。
     *  v1.5：原来固定 -48 dB 会把远场约 -50 dB 的人声判为静音，窗口不延长。 */
    public static final float SPEECH_DB = -54f;
    public static final float SPEECH_MARGIN_DB = 6f;

    public static final String ACTION_TAP = "com.local.dingvoice.TAP";
    public static final String ACTION_RELOAD = "com.local.dingvoice.RELOAD";
    public static final String ACTION_PING = "com.local.dingvoice.PING";
    public static final String ACTION_PREFS = "com.local.dingvoice.PREFS";
    public static final String ACTION_PROBE = "com.local.dingvoice.PROBE";
    public static final String ACTION_REC = "com.local.dingvoice.REC";
    public static final String ACTION_RATE = "com.local.dingvoice.RATE";

    // 供悬浮球 / 主界面读取的静态快照（只在主线程写）
    public static volatile boolean sRunning;
    public static volatile boolean sLoading;
    public static volatile boolean sEngineReady;
    public static volatile boolean sAudioOn;
    public static volatile int sState = ST_IDLE;
    public static volatile long sListenUntil;
    public static volatile long sListenStart;
    public static volatile long sConfirmUntil;
    public static volatile float sDb = -120f;
    /** 慢跟踪的环境底噪（dB），仅在 IDLE 更新；用于自适应语音活动门限。 */
    private static float sFloorDb = -62f;
    public static volatile String sLastId = "";
    public static volatile long sLastAt;
    public static volatile String sLastErr = "";
    /** v2.4 反馈：LISTEN 中最近一次检测到人声的时刻（悬浮球显示「正在听」脉冲环）。 */
    public static volatile long sSpeechAt;
    /** v2.4 反馈：悬浮球闪环 0 无 / 1 成功(绿) / 2 失败(红) / 3 已收到(白) / 4 轻提示(琥珀)，配合 sFlashAt 显示 450 ms。 */
    public static volatile int sFlashKind;
    public static volatile long sFlashAt;
    /** v2.5 前端健康自检（对应原厂 AI_VP_SYS_MIC_CHANNEL_LOST / MIC_LV_MISMATCH）："" 正常 / "mic_silent" / "mic_clip"。 */
    public static volatile String sMicDiag = "";

    private static final int NOTIF_ID = 1;
    private static final String CHANNEL = "dv";

    private final Handler main = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private CommandExecutor exec;
    private final KwsEngine kws = new KwsEngine();
    private AudioSource audio;
    private FloatingMic ball;
    private PowerManager.WakeLock wl;
    /** v1.7：唤醒成功时点亮屏幕用（只在屏幕熄灭时获取，2.5 s 自动释放）。 */
    private PowerManager.WakeLock screenWl;
    private int reloadSeq;
    private boolean justCreated;
    private String lastAudioErr = "";
    private boolean listenExtLogged;
    /** v2.5：本次 LISTEN 是否已播过「还在吗」沉默提示。 */
    private boolean sPrompted;
    /** v2.5：上次麦克风健康自检时刻。 */
    private long lastDiagAt;
    /** 调试任务（探测/录音/测速）进行中：暂停常规音频恢复，避免抢占麦克风。 */
    private boolean extBusy;
    /** v1.6 诊断：IDLE 下被忽略的命令词命中，最多保留最近 12 段 3 s 原始音频。 */
    private static final int IDLE_CLIP_MAX = 12;
    private static final int IDLE_CLIP_SEC = 3;

    private final Runnable tick = new Runnable() {
        public void run() {
            long now = SystemClock.uptimeMillis();
            // v2.5 沉默提示：LISTEN 且一直没开口 → 4 s 时先轻提示（琥珀闪环 + prompt 音），8 s 超时仍走 err
            if (sState == ST_LISTEN && !sPrompted && now <= sListenUntil
                    && sSpeechAt < sListenStart && now - sListenStart >= LISTEN_PROMPT_MS) {
                sPrompted = true;
                Beep.prompt();
                flash(4);
                Logs.add("VC", "listen silent prompt (no speech in " + (LISTEN_PROMPT_MS / 1000) + "s)");
            }
            if (sState == ST_LISTEN && now > sListenUntil) {
                sState = ST_IDLE;
                Logs.add("VC", "listen timeout -> idle");
                Beep.err();   // v2.4：窗口超时也播失败提示音，避免用户以为没唤醒/没听到
                afterIdle();
                notifyState();
            } else if (sState == ST_CONFIRM && now > sConfirmUntil) {
                sState = ST_IDLE;
                exec.clearConfirm();
                Logs.add("VC", "confirm timeout -> idle");
                Beep.err();
                afterIdle();
                notifyState();
            }
            if (ball != null) ball.refresh();
            if (sAudioOn && now - lastLvlLog >= 1000) {
                lastLvlLog = now;
                android.util.Log.i("DingVoice", "LVL " + String.format("%.1f", sDb));
            }
            // v2.5 前端健康自检：每 5 s 看最近 3 s（AGC 前）峰值/RMS，长期无声或持续贴顶才记日志
            if (sAudioOn && audio != null && now - lastDiagAt >= 5000) {
                lastDiagAt = now;
                float[] st = audio.recentStats(3);
                String d = "";
                if (st[1] < -85f) d = "mic_silent";
                else if (st[0] > -1.0f) d = "mic_clip";
                if (!d.equals(sMicDiag)) {
                    sMicDiag = d;
                    Logs.add("MIC", String.format(Locale.US, "diag=%s rms=%.1f peak=%.1f",
                            d.isEmpty() ? "ok" : d, st[1], st[0]));
                }
            }
            // 100 ms（原 150 ms）：悬浮球反馈（说话脉冲 / 闪环淡出）更跟手
            main.postDelayed(this, 100);
        }
    };
    private long lastLvlLog;

    public static void sendAction(Context c, String action) {
        Intent i = new Intent(c, VoiceService.class).setAction(action);
        try {
            if (Build.VERSION.SDK_INT >= 26 && !sRunning) {
                c.startForegroundService(i);
            } else {
                c.startService(i);
            }
        } catch (Throwable t) {
            Logs.add("VC", "sendAction " + action + " fail " + t);
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        prefs = new Prefs(this);
        exec = new CommandExecutor(this);
        Beep.init(this);
        createChannel();
        startForeground(NOTIF_ID, buildNotification());
        ball = new FloatingMic(this);
        sState = ST_IDLE;
        sRunning = true;
        main.post(tick);
        ensureBatteryWhitelisted();
        reload("create");
        justCreated = true;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String a = intent == null ? null : intent.getAction();
        boolean cold = justCreated;
        justCreated = false;
        if (ACTION_TAP.equals(a)) {
            onTap();
        } else if (ACTION_RELOAD.equals(a)) {
            // 冷启动时 onCreate 已经触发过一次 reload，跳过这次以避免连续加载两遍模型
            if (cold) {
                Logs.add("VC", "skip redundant reload right after create");
            } else {
                reload("intent");
            }
        } else if (ACTION_PREFS.equals(a)) {
            applyPrefs();
        } else if (ACTION_PROBE.equals(a)) {
            startProbe();
        } else if (ACTION_REC.equals(a)) {
            startRec(intent.getIntExtra("cfg", 0), intent.getIntExtra("sec", 8));
        } else if (ACTION_RATE.equals(a)) {
            startRateTest();
        }
        return START_STICKY;
    }

    /**
     * 加入系统电量白名单：否则应用在后台进入 app idle 后，进程一旦被回收，
     * START_STICKY 拉起的服务会被系统以 "Stopping service due to app idle" 立即停掉。
     * 有 root 时直接写 whitelist；无 root 时静默失败，由主界面按钮引导用户授权。
     */
    private void ensureBatteryWhitelisted() {
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && pm.isIgnoringBatteryOptimizations(getPackageName())) return;
            Root.exec("dumpsys deviceidle whitelist +" + getPackageName(), new Root.Cb() {
                public void done(boolean ok, String out) {
                    Logs.add("VC", "battery whitelist " + (ok ? "ok" : "fail") + " " + out);
                }
            });
        } catch (Throwable ignored) {
        }
    }

    /** 调试：探测各采样率下 HAL 的实际送数速率。 */
    private void startRateTest() {
        Logs.add("RATE", "begin");
        extBusy = true;
        stopAudio();
        acquireWakeLock();
        new Thread(new Runnable() {
            public void run() {
                try {
                    RateTest.run(getApplicationContext());
                } catch (Throwable t) {
                    Logs.add("RATE", "err " + t);
                }
                main.post(new Runnable() {
                    public void run() {
                        Logs.add("RATE", "done");
                        releaseWakeLock();
                        reload("after-rate");
                    }
                });
            }
        }, "dv-rate").start();
    }

    /** 调试：按指定配置录一段原始音频到 files/rec.wav，结束后恢复监听。 */
    private void startRec(final int cfg, final int sec) {
        Logs.add("REC", "begin cfg=" + cfg + " (" + Rec.cfgDesc(cfg) + ") sec=" + sec);
        extBusy = true;
        stopAudio();
        acquireWakeLock();
        new Thread(new Runnable() {
            public void run() {
                String msg = "";
                try {
                    msg = Rec.run(getApplicationContext(), cfg, sec, null);
                } catch (Throwable t) {
                    msg = "ERR " + t;
                }
                final String s = msg;
                main.post(new Runnable() {
                    public void run() {
                        Logs.add("REC", "saved " + s);
                        releaseWakeLock();
                        reload("after-rec");
                    }
                });
            }
        }, "dv-rec").start();
    }

    /** 调试：暂停采集与识别，跑一轮 AudioRecord 形态探测，结束后自动恢复。 */
    private void startProbe() {
        Logs.add("PROBE", "begin");
        extBusy = true;
        stopAudio();
        acquireWakeLock();
        new Thread(new Runnable() {
            public void run() {
                String msg = "ok";
                try {
                    Probe.run(getApplicationContext(), null);
                } catch (Throwable t) {
                    msg = String.valueOf(t);
                }
                final String s = msg;
                main.post(new Runnable() {
                    public void run() {
                        Logs.add("PROBE", "end " + s);
                        releaseWakeLock();
                        reload("after-probe");
                    }
                });
            }
        }, "dv-probe").start();
    }

    @Override
    public void onDestroy() {
        sRunning = false;
        main.removeCallbacks(tick);
        sState = ST_IDLE;
        stopAudio();
        kws.release();
        sEngineReady = false;
        sLoading = false;
        if (ball != null) ball.destroy();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // ---------------------------------------------------------------- reload

    private void reload(final String why) {
        final int seq = ++reloadSeq;
        extBusy = false;
        sState = ST_IDLE;
        exec.clearConfirm();
        stopAudio();
        sEngineReady = false;
        if (prefs.floatEnabled()) {
            ball.show();
        } else {
            ball.hide();
        }
        boolean canRec = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        Logs.add("VC", "reload(" + why + ") wake=" + prefs.wakeEnabled() + " float=" + prefs.floatEnabled()
                + " rec=" + canRec);
        if (!canRec) {
            kws.release();
            sLoading = false;
            sLastErr = "no RECORD_AUDIO";
            return;
        }
        sLoading = true;
        sLastErr = "";
        new Thread(new Runnable() {
            public void run() {
                final boolean ok = kws.load(getApplicationContext(), prefs.threshold(), prefs.score(), new KwsEngine.Listener() {
                    public void onKeyword(final String id, final String raw, final boolean replay) {
                        main.post(new Runnable() {
                            public void run() {
                                handleKeyword(id, raw, replay);
                            }
                        });
                    }
                });
                main.post(new Runnable() {
                    public void run() {
                        if (seq != reloadSeq) return;
                        sLoading = false;
                        sEngineReady = ok;
                        if (!ok) {
                            sLastErr = "model load failed";
                            notifyState();
                            return;
                        }
                        if (prefs.wakeEnabled()) startAudio();
                        notifyState();
                    }
                });
            }
        }, "dv-loader").start();
    }

    // ---------------------------------------------------------------- prefs

    /** 不重载模型，只应用「常驻唤醒 / 悬浮球」开关。 */
    private void applyPrefs() {
        if (extBusy) return;
        if (prefs.floatEnabled()) {
            ball.show();
        } else {
            ball.hide();
        }
        if (prefs.wakeEnabled()) {
            if (sEngineReady && !sAudioOn) startAudio();
        } else {
            if (sState != ST_IDLE) {
                sState = ST_IDLE;
                exec.clearConfirm();
                Logs.add("VC", "wake off -> cancel session");
            }
            stopAudio();
        }
        Logs.add("VC", "prefs wake=" + prefs.wakeEnabled() + " float=" + prefs.floatEnabled());
        notifyState();
    }

    // ---------------------------------------------------------------- audio

    private void startAudio() {
        if (audio == null) {
            audio = new AudioSource(new AudioSource.Sink() {
                public void onFrame(float[] samples, int n, float rms, float db) {
                    sDb = db;
                    if (sState == ST_IDLE) {
                        if (db < sFloorDb) sFloorDb += 0.1f * (db - sFloorDb);   // 底噪变低：≈1 s 跟随
                        else sFloorDb += 0.01f * (db - sFloorDb);                // 底噪变高：≈10 s 缓升
                    }
                    float speechThr = Math.max(SPEECH_DB, sFloorDb + SPEECH_MARGIN_DB);
                    if (sState == ST_LISTEN && db > speechThr && SystemClock.uptimeMillis() - sListenStart > WAKE_GUARD_MS) {
                        long now = SystemClock.uptimeMillis();
                        sSpeechAt = now;   // v2.4：悬浮球「正在听」脉冲反馈
                        if (now <= sListenUntil) {
                            long cap = sListenStart + LISTEN_MAX_MS;
                            long want = Math.min(now + LISTEN_EXTEND_MS, cap);
                            if (want > sListenUntil) {
                                sListenUntil = want;
                                if (!listenExtLogged) {
                                    listenExtLogged = true;
                                    Logs.add("VC", "listen extended by speech -> max " + LISTEN_MAX_MS / 1000 + "s");
                                }
                            }
                        }
                    }
                    // v2.5：IDLE 态下提示音（ok/err/heard 等）播放期间短暂屏蔽 KWS，避免提示音自触发；
                    // LISTEN/CONFIRM 不屏蔽（唤醒音之后紧接的就是命令，oneshot 回溯也在此态）。
                    boolean mute = (sState == ST_IDLE) && Beep.busy();
                    if (sAudioOn && kws.isReady() && !mute) kws.feed(samples, n);
                }

                /** v2.5 oneshot：回溯重放帧（不参与电平/底噪/延窗统计，只喂 KWS 并带 replay 标记）。 */
                public void onReplay(float[] samples, int n) {
                    if (sAudioOn && kws.isReady()) kws.feed(samples, n, true);
                }

                public void onError(String msg) {
                    if (!msg.equals(lastAudioErr)) {
                        lastAudioErr = msg;
                        sLastErr = msg;
                        Logs.add("AUD", msg);
                    }
                }
            });
        }
        if (!audio.isRunning()) audio.start();
        sAudioOn = true;
        acquireWakeLock();
        Logs.add("VC", "audio start");
    }

    private void stopAudio() {
        sAudioOn = false;
        AudioSource a = audio;
        audio = null;
        if (a != null) {
            a.stop();
            Logs.add("VC", "audio stop");
        }
        releaseWakeLock();
    }

    /** 息屏后保持监听：录音期间持有 PARTIAL_WAKE_LOCK，避免 CPU 休眠导致采集停滞。 */
    private void acquireWakeLock() {
        try {
            if (wl == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                if (pm == null) return;
                wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "dv:audio");
                wl.setReferenceCounted(false);
            }
            if (!wl.isHeld()) wl.acquire();
        } catch (Throwable t) {
            Logs.add("VC", "wakelock acquire fail " + t);
        }
    }

    private void releaseWakeLock() {
        try {
            if (wl != null && wl.isHeld()) wl.release();
        } catch (Throwable ignored) {
        }
    }

    // ---------------------------------------------------------------- state machine

    private void onTap() {
        if (sState == ST_LISTEN) {
            sState = ST_IDLE;
            Logs.add("VC", "tap cancel -> idle");
            Beep.err();
            afterIdle();
        } else if (sState == ST_CONFIRM) {
            sState = ST_IDLE;
            exec.clearConfirm();
            Logs.add("VC", "tap cancel confirm");
            Beep.err();
            afterIdle();
        } else {
            enterListen(true);
        }
    }

    private void enterListen(boolean fromTap) {
        if (!kws.isReady()) {
            Logs.add("VC", "engine not ready, ignore " + (fromTap ? "tap" : "wake"));
            Beep.err();
            return;
        }
        if (!sAudioOn) startAudio();
        sState = ST_LISTEN;
        sListenStart = SystemClock.uptimeMillis();
        sListenUntil = sListenStart + LISTEN_WINDOW_MS;
        listenExtLogged = false;
        sSpeechAt = 0;
        sPrompted = false;
        wakeScreen(fromTap ? "tap" : "wake");
        Beep.wake();
        // v2.5 oneshot：语音唤醒后把最近 500 ms 音频回溯重放给 KWS，补回唤醒词之后被 reset 丢掉的命令开头
        if (!fromTap && audio != null) {
            audio.requestReplay(ONESHOT_REPLAY_MS);
            Logs.add("VC", "oneshot replay " + ONESHOT_REPLAY_MS + "ms");
        }
        Logs.add("VC", (fromTap ? "tap" : "wake") + " -> listen " + (LISTEN_WINDOW_MS / 1000) + "s");
        notifyState();
    }

    /**
     * v1.7：唤醒成功时点亮屏幕（屏幕已亮则什么都不做）。
     * 优先走 PowerManager：SCREEN_BRIGHT_WAKE_LOCK | ACQUIRE_CAUSES_WAKEUP，持 2.5 s 后自动释放，
     * 之后按系统息屏超时（本机 120 s）走；ON_AFTER_RELEASE 让释放后重新计时。
     * 1.2 s 后若仍处于非交互状态，兜底用 root `input keyevent 224`（KEYCODE_WAKEUP，只唤醒不切换）。
     */
    private void wakeScreen(String why) {
        final PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm == null) return;
        if (pm.isInteractive()) return;
        try {
            if (screenWl == null) {
                screenWl = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                        | PowerManager.ACQUIRE_CAUSES_WAKEUP
                        | PowerManager.ON_AFTER_RELEASE, "dv:screen");
                screenWl.setReferenceCounted(false);
            }
            screenWl.acquire(2500);
            Logs.add("VC", "screen wake by " + why);
        } catch (Throwable t) {
            Logs.add("VC", "screen wake fail " + t);
        }
        main.postDelayed(new Runnable() {
            public void run() {
                try {
                    if (!pm.isInteractive()) {
                        Root.exec("input keyevent 224", null);
                        Logs.add("VC", "screen wake fallback keyevent 224");
                    }
                } catch (Throwable ignored) {
                }
            }
        }, 1200);
    }

    private void afterIdle() {
        if (!prefs.wakeEnabled()) stopAudio();
        notifyState();
    }

    /** 主线程。replay=true 表示来自 oneshot 回溯重放帧（v2.5）。 */
    private void handleKeyword(String id, String raw, boolean replay) {
        long now = SystemClock.uptimeMillis();
        // v2.5 oneshot：回溯重放里再次命中的唤醒词（刚进入 LISTEN 的 1 s 内）直接忽略，
        // KwsEngine 已 reset 流，紧接着重放里的命令词会以 replay=true 正常命中并执行。
        if (replay && "wake".equals(id) && sState == ST_LISTEN && now <= sListenUntil) {
            Logs.add("HIT", "oneshot replay wake dup ignored");
            return;
        }
        sLastId = id;
        sLastAt = now;
        prefs.setLastHit(id, System.currentTimeMillis());
        int st = sState;
        Logs.add("HIT", (raw == null || raw.isEmpty() ? id : raw) + " state=" + st);

        if (st == ST_CONFIRM) {
            // 确认阶段：说「确认关机 / 确定关机」或再说一次「关机」都算确认
            // （"确认关机" 说快了可能先命中的是 "关机"，不能再当成取消）
            // v1.6：删掉裸「确认 / 确定」——日常「确认一下时间」会误命中并直接关机，风险过高。
            if (("confirm_shutdown".equals(id) || "shutdown".equals(id)) && now <= sConfirmUntil) {
                sState = ST_IDLE;
                Logs.add("VC", "shutdown confirmed by " + id);
                executeAsync("shutdown", true);
                return;
            }
            Logs.add("VC", "confirm cancelled by " + id);
            exec.clearConfirm();
            sState = ST_IDLE;
            // 确认态被别的词打断：给失败/取消提示音（若命中唤醒词，下面 enterListen 会改播唤醒音）
            if (!"wake".equals(id)) {
                Beep.err();
                afterIdle();
                return;
            }
        }

        if ("wake".equals(id)) {
            enterListen(false);
            return;
        }

        if (sState == ST_LISTEN && now <= sListenUntil) {
            if ("shutdown".equals(id)) {
                sState = ST_CONFIRM;
                sConfirmUntil = now + CommandExecutor.CONFIRM_WINDOW_MS;
                exec.armShutdown();
                Beep.confirmArm();
                Logs.add("VC", "shutdown armed: say confirm within " + (CommandExecutor.CONFIRM_WINDOW_MS / 1000) + "s");
                notifyState();
                return;
            }
            if ("confirm_shutdown".equals(id)) {
                Logs.add("VC", "confirm without pending -> ignored");
                Beep.err();
                return;
            }
            sState = ST_IDLE;
            executeAsync(id, false);
            afterIdle();
        } else {
            Logs.add("VC", "ignored(idle): " + id);
            diagIdleHit(id);
        }
    }

    /**
     * v2.4：命令执行移出主线程，并做「即时反馈 + 结果反馈」：
     *  - 命中瞬间悬浮球白闪（已收到）；
     *  - 若执行超过 ~70 ms（如启动 App、root 操作）补播一声很轻的 heard()，填充等待；
     *  - 执行完成后再播 ok/err、悬浮球绿/红闪，并记录耗时（CMD: exec id ok 123ms）。
     */
    private void executeAsync(final String id, final boolean shutdown) {
        final long t0 = SystemClock.uptimeMillis();
        flash(3);
        final java.util.concurrent.atomic.AtomicBoolean done = new java.util.concurrent.atomic.AtomicBoolean(false);
        main.postDelayed(new Runnable() {
            public void run() {
                if (!done.get()) Beep.heard();
            }
        }, 70);
        new Thread(new Runnable() {
            public void run() {
                boolean ok;
                try {
                    ok = shutdown ? exec.doShutdown() : exec.execute(id);
                } catch (Throwable t) {
                    Logs.add("CMD", id + " exec exception " + t);
                    ok = false;
                }
                final long ms = SystemClock.uptimeMillis() - t0;
                done.set(true);
                final boolean fok = ok;
                main.post(new Runnable() {
                    public void run() {
                        if (shutdown) Logs.add("VC", "shutdown " + (fok ? "ok" : "fail (no root?)"));
                        Logs.add("CMD", "exec " + id + " " + (fok ? "ok" : "fail") + " " + ms + "ms");
                        if (fok) Beep.ok(); else Beep.err();
                        flash(fok ? 1 : 2);
                        notifyState();
                    }
                });
            }
        }, "dv-exec").start();
    }

    /** 悬浮球反馈闪环：1 成功 / 2 失败 / 3 已收到（450 ms 内由 FloatingMic 绘制淡出）。 */
    private void flash(int kind) {
        sFlashKind = kind;
        sFlashAt = SystemClock.uptimeMillis();
        FloatingMic b = ball;
        if (b != null) b.refresh();
    }

    /**
     * v1.6 误触发诊断：IDLE 下被忽略的命令词命中，记录命中前 3 s 的原始电平（AGC 前）并落盘 3 s WAV，
     * 存到 files/false_hits/（最多保留最近 12 段），方便事后判断是环境噪声、电视/人声还是子串误触。
     */
    private void diagIdleHit(String id) {
        AudioSource a = audio;
        if (a == null) return;
        float[] st = a.recentStats(IDLE_CLIP_SEC);
        String clip = "";
        try {
            File dir = new File(getFilesDir(), "false_hits");
            String ts = new SimpleDateFormat("MMdd_HHmmss", Locale.US).format(new Date());
            String name = "f_" + ts + "_" + id + ".wav";
            if (a.dumpRecentWav(new File(dir, name), IDLE_CLIP_SEC)) {
                clip = name;
                File[] fs = dir.listFiles();
                if (fs != null && fs.length > IDLE_CLIP_MAX) {
                    Arrays.sort(fs, new java.util.Comparator<File>() {
                        public int compare(File x, File y) {
                            return x.getName().compareTo(y.getName());
                        }
                    });
                    for (int i = 0; i < fs.length - IDLE_CLIP_MAX; i++) fs[i].delete();
                }
            }
        } catch (Throwable ignored) {
        }
        Logs.add("VC", String.format(Locale.US, "idle hit peak3s=%.1f rms3s=%.1f clip=%s",
                st[0], st[1], clip.isEmpty() ? "fail" : clip));
    }

    // ---------------------------------------------------------------- notification

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null && nm.getNotificationChannel(CHANNEL) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "龙猫语音助手", NotificationManager.IMPORTANCE_LOW);
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification buildNotification() {
        Intent i = new Intent(this, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(this, 0, i, PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            b = new Notification.Builder(this, CHANNEL);
        } else {
            b = new Notification.Builder(this);
        }
        Intent tap = new Intent(this, VoiceService.class).setAction(ACTION_TAP);
        PendingIntent tapPi = PendingIntent.getService(this, 1, tap, PendingIntent.FLAG_UPDATE_CURRENT);
        b.setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("龙猫语音助手运行中")
                .setContentText(notifText())
                .setOngoing(true)
                .setShowWhen(false)
                .setContentIntent(pi)
                .addAction(new Notification.Action.Builder(
                        android.R.drawable.ic_btn_speak_now, "立即聆听", tapPi).build());
        return b.build();
    }

    private String notifText() {
        if (!sEngineReady) return sLoading ? "模型加载中…" : "模型未加载，点按打开设置";
        if (sState == ST_LISTEN) return "正在聆听，请说指令";
        if (sState == ST_CONFIRM) return "请说「确认关机」或再说一次「关机」";
        return prefs != null && prefs.wakeEnabled() ? "说「龙猫龙猫」或点悬浮球" : "点悬浮球或此处按钮开始聆听";
    }

    /** 状态变化时刷新常驻通知文案（失败忽略）。 */
    private void notifyState() {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(NOTIF_ID, buildNotification());
        } catch (Throwable ignored) {
        }
    }
}
