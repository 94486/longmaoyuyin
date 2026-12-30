package com.local.dingvoice;

import android.content.Context;
import android.content.res.AssetManager;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.Random;

/**
 * 提示音：Kenney Interface Sounds（CC0 1.0，https://kenney.nl/assets/interface-sounds），
 * 预解码成 48k 单声道 16bit PCM 放在 assets/sfx/ 下，用 AudioTrack 播放。
 *
 * 音色（同一套现代 UI 音效，音色统一、走向可区分）：
 *   wake()       wake1/2/3 —— 三个同风格上行确认音（confirmation_001/002/003）随机且不连续重复
 *                               （v2.5，借鉴原厂 TVSWakeupReplyManager 多应答音随机）：已唤醒 / 开始聆听
 *   ok()         confirmation_004 —— 0.38s 完整上行五音（更长更饱满）：指令执行成功
 *   err()        soft two-tone    —— 0.36s 柔和下行双音 B4→G4（纯正弦 + 少量二次谐波、缓起缓落、无噪）：指令执行失败 / 取消 / 超时（v2.8）
 *   confirmArm() question_003     —— 0.27s 上扬询问音：已识别「关机」，等待说「确认」
 *   heard()      select_001       —— 0.06s 极短轻点（额外 ×0.55，很轻）：命令已收到、正在执行（慢命令预反馈）
 *   prompt()     question_002     —— 0.30s 下行三音（RMS 0.11，轻）：聆听窗口内一直没开口的「还在吗」提示（v2.5）
 *   （v2.8：失败音由 Kenney error_007 换成自合成柔和下行双音，去掉原来的噪/闷底噪）
 *
 * 播放联动（v2.5）：busy() 在任一提示音播放期间（时长 + 150 ms 余量）为 true，
 *   VoiceService 仅在 IDLE 态据此短暂屏蔽 KWS 输入，避免 ok/err 等提示音自触发；
 *   LISTEN/CONFIRM 态不屏蔽（唤醒音之后紧接的就是命令）。
 *
 * 音量：跟随系统媒体音量（USAGE_MEDIA → STREAM_MUSIC），不抬高、不改写、不还原音量；
 *   按机身音量键或说「音量加 / 音量减 / 静音」调的都是媒体音量，提示音随之变大变小。
 *   PCM 已按 RMS≈0.15 归一（峰值 ≤0.61），播放时再乘 GAIN(0.65)，轻、不抢、不刺耳；
 *   「测试提示音」四连播再乘 DEMO_GAIN(0.85)，比单次提示再低约 1.4 dB。
 */
public final class Beep {
    private static final int RATE = 48000;
    /** 播放总增益：PCM 已按响度归一（RMS≈0.15），0.65 让提示音轻柔，不抢环境音。 */
    private static final float GAIN = 0.65f;
    /** 测试四连播的额外增益（避免主界面点一下就连响四下太吵）。 */
    private static final float DEMO_GAIN = 0.85f;
    /** demo 中各音之间的停顿。 */
    private static final int GAP_MS = 150;
    /** 输出缓冲：小 buffer + 分块写入（大 buffer 在 MTK HAL 上会 BUFFER TIMEOUT 提前停播）。 */
    private static final int BUF_MS = 150;
    private static final int PRE_MS = 60;
    private static final int CHUNK_MS = 80;

    private static Context appCtx;
    private static Handler bg;
    private static AudioTrack cur;
    private static short[][] pcmWakes;          // v2.5：wake1/wake2/wake3（或兼容旧的单个 wake.pcm）
    private static short[] pcmOk, pcmErr, pcmArm, pcmDemo, pcmHeard, pcmPrompt;
    private static boolean loaded;
    private static boolean loadTried;
    private static final Random RND = new Random();
    private static int lastWakeIdx = -1;
    /** v2.5：提示音播放占用截止时间（uptimeMillis），busy() 供 VoiceService 屏蔽 KWS。 */
    private static volatile long busyUntil;

    private static final Runnable RELEASER = new Runnable() {
        public void run() {
            releaseCurrent();
        }
    };

    private Beep() {
    }

    public static void init(Context c) {
        if (c != null && appCtx == null) appCtx = c.getApplicationContext();
        ensureBg();
        ensureLoaded();
    }

    /** 兼容旧调用：只保证线程存在。 */
    public static void init() {
        ensureBg();
    }

    private static synchronized void ensureBg() {
        if (bg != null) return;
        HandlerThread t = new HandlerThread("dv-beep");
        t.start();
        bg = new Handler(t.getLooper());
    }

    /** 读取 assets/sfx/*.pcm（约 100KB，耗时几毫秒），失败则标记为未加载走合成兜底。 */
    private static synchronized void ensureLoaded() {
        if (loaded || loadTried) return;
        Context c = appCtx;
        if (c == null) return;
        loadTried = true;
        java.util.ArrayList<short[]> wk = new java.util.ArrayList<short[]>();
        for (String nm : new String[]{"wake1", "wake2", "wake3"}) {
            short[] p = loadPcm(c, nm);
            if (p != null) wk.add(p);
        }
        if (wk.isEmpty()) {
            // 兼容旧资源：只有单个 wake.pcm 时退化为单音
            short[] old = loadPcm(c, "wake");
            if (old != null) wk.add(old);
        }
        pcmWakes = wk.toArray(new short[0][]);
        pcmOk = loadPcm(c, "ok");
        pcmErr = loadPcm(c, "err");
        pcmArm = loadPcm(c, "arm");
        pcmHeard = loadPcm(c, "heard");
        pcmPrompt = loadPcm(c, "prompt");
        if (pcmHeard != null) {
            for (int i = 0; i < pcmHeard.length; i++) {
                pcmHeard[i] = (short) (pcmHeard[i] * 0.55f);   // 比 ok 再低 ~10 dB，只作「收到」轻点
            }
        }
        loaded = pcmWakes.length > 0 && pcmOk != null && pcmErr != null && pcmArm != null && pcmHeard != null;
        if (loaded) {
            pcmDemo = concat(pcmWakes[0], gap(GAP_MS), pcmOk, gap(GAP_MS), pcmErr, gap(GAP_MS), pcmArm);
            StringBuilder wd = new StringBuilder();
            for (short[] w : pcmWakes) wd.append(wd.length() > 0 ? "/" : "").append(ms(w)).append("ms");
            Logs.add("BEEP", "sfx loaded: wake[" + wd + "] ok=" + ms(pcmOk) + "ms err=" + ms(pcmErr) + "ms arm="
                    + ms(pcmArm) + "ms heard=" + ms(pcmHeard) + "ms prompt=" + (pcmPrompt == null ? 0 : ms(pcmPrompt))
                    + "ms (media stream)");
        } else {
            Logs.add("BEEP", "sfx missing, use synth fallback");
        }
    }

    /** 已唤醒 / 点击悬浮球或通知：随机选一个上行确认音（不连续重复，v2.5）。 */
    public static void wake() {
        ensureBg();
        if (!loaded && !loadTried) ensureLoaded();
        bg.post(new Runnable() {
            public void run() {
                short[][] ws = pcmWakes;
                if (loaded && ws != null && ws.length > 0) {
                    int n = ws.length;
                    int idx = n == 1 ? 0 : RND.nextInt(n);
                    if (n > 1 && idx == lastWakeIdx) idx = (idx + 1) % n;
                    lastWakeIdx = idx;
                    playNow("wake" + (idx + 1), ws[idx]);
                } else {
                    playSynth("wake", synthTones("wake"));
                }
            }
        });
    }

    /** 聆听窗口内一直没开口：很轻的「还在吗」下行提示音（v2.5）。 */
    public static void prompt() {
        ensureBg();
        if (!loaded && !loadTried) ensureLoaded();
        bg.post(new Runnable() {
            public void run() {
                if (loaded && pcmPrompt != null) playNow("prompt", pcmPrompt);
                else playSynth("prompt", synthTones("prompt"));
            }
        });
    }

    /** v2.5：提示音是否正在播放（含 150 ms 余量），用于 IDLE 态短暂屏蔽 KWS。 */
    public static boolean busy() {
        return SystemClock.uptimeMillis() < busyUntil;
    }

    /** 指令执行成功：完整上行五音。 */
    public static void ok() {
        key("ok");
    }

    /** 执行失败 / 取消 / 超时：短促下行音。 */
    public static void err() {
        key("err");
    }

    /** 进入关机确认态：上扬询问音。 */
    public static void confirmArm() {
        key("arm");
    }

    /** 命令已收到 / 慢命令正在执行：极短轻点（仅在执行超过 ~70 ms 时补播）。 */
    public static void heard() {
        key("heard");
    }

    /** 当前媒体音量（用于 UI 提示）。 */
    public static String mediaVolumeText() {
        Context c = appCtx;
        AudioManager am = c == null ? null : (AudioManager) c.getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return "";
        try {
            return am.getStreamVolume(AudioManager.STREAM_MUSIC) + "/" + am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        } catch (Throwable t) {
            return "";
        }
    }

    /** 主界面「测试提示音」：依次播 唤醒 / 成功 / 失败 / 确认 四个音。 */
    public static void demo() {
        ensureBg();
        if (!loaded && !loadTried) ensureLoaded();
        bg.post(new Runnable() {
            public void run() {
                if (loaded) {
                    playNow("demo", pcmDemo);
                } else {
                    playSynth("demo", new int[][]{{1046, 140}, {0, GAP_MS}, {1046, 100}, {1568, 160},
                            {0, GAP_MS}, {523, 140}, {349, 200}, {0, GAP_MS}, {1046, 140}, {1046, 140}});
                }
            }
        });
    }

    private static void key(final String name) {
        ensureBg();
        if (!loaded && !loadTried) ensureLoaded();
        bg.post(new Runnable() {
            public void run() {
                if (loaded) {
                    playNow(name, pcmFor(name));
                } else {
                    playSynth(name, synthTones(name));
                }
            }
        });
    }

    private static short[] pcmFor(String name) {
        if ("ok".equals(name)) return pcmOk;
        if ("err".equals(name)) return pcmErr;
        if ("arm".equals(name)) return pcmArm;
        if ("heard".equals(name)) return pcmHeard;
        if ("prompt".equals(name)) return pcmPrompt;
        return pcmWakes != null && pcmWakes.length > 0 ? pcmWakes[0] : null;
    }

    // ---------------------------------------------------------------- 播放

    /** 在 bg 线程执行：打断上一个提示音，播当前音，播完自动释放。 */
    private static void playNow(String name, short[] pcm) {
        if (pcm == null || pcm.length == 0) return;
        releaseCurrent();
        Context ctx = appCtx;
        AudioManager am = ctx == null ? null : (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        String vol = "?";
        if (am != null) {
            try {
                vol = am.getStreamVolume(AudioManager.STREAM_MUSIC) + "/" + am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            } catch (Throwable ignored) {
            }
        }
        int dur = ms(pcm);

        AudioTrack tr = null;
        try {
            int min = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            int bufBytes = Math.max(Math.max(min, 0) * 2, RATE * BUF_MS / 1000 * 2);
            tr = new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build())
                    .setAudioFormat(new AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(RATE)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build())
                    .setBufferSizeInBytes(bufBytes)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build();
            if (tr.getState() != AudioTrack.STATE_INITIALIZED) {
                Logs.add("BEEP", name + " track state=" + tr.getState());
                try {
                    tr.release();
                } catch (Throwable ignored) {
                }
                return;
            }
            float g = "demo".equals(name) ? GAIN * DEMO_GAIN : GAIN;
            short[] tmp = scaled(pcm, g);
            // 先预写一小段再 play，避免欠载爆音；随后边播边分块写剩余数据。
            int pre = Math.min(tmp.length, RATE * PRE_MS / 1000);
            tr.write(tmp, 0, pre);
            tr.play();
            cur = tr;
            busyUntil = SystemClock.uptimeMillis() + dur + 150;
            int off = pre;
            while (off < tmp.length) {
                int n = Math.min(tmp.length - off, RATE * CHUNK_MS / 1000);
                int w = tr.write(tmp, off, n);
                if (w <= 0) break;
                off += w;
            }
            int bufDur = bufBytes * 1000 / (2 * RATE);
            Logs.add("BEEP", name + " played " + dur + "ms gain=" + g + " mediaVol=" + vol + " buf=" + bufDur + "ms");
            bg.removeCallbacks(RELEASER);
            bg.postDelayed(RELEASER, bufDur + 250);
        } catch (Throwable t) {
            Logs.add("BEEP", name + " play err " + t);
            if (tr != null) {
                try {
                    tr.release();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** 按增益缩放（等于 1 时直接复用原数组）。 */
    private static short[] scaled(short[] pcm, float gain) {
        if (gain == 1.0f) return pcm;
        short[] tmp = new short[pcm.length];
        for (int i = 0; i < pcm.length; i++) {
            tmp[i] = (short) Math.round(pcm[i] * gain);
        }
        return tmp;
    }

    private static void releaseCurrent() {
        if (bg != null) bg.removeCallbacks(RELEASER);
        AudioTrack t = cur;
        cur = null;
        if (t != null) {
            try {
                t.stop();
            } catch (Throwable ignored) {
            }
            try {
                t.release();
            } catch (Throwable ignored) {
            }
        }
    }

    // ---------------------------------------------------------------- 资源加载 / 兜底合成

    private static short[] loadPcm(Context c, String name) {
        InputStream in = null;
        try {
            AssetManager am = c.getAssets();
            in = am.open("sfx/" + name + ".pcm");
            ByteArrayOutputStream bo = new ByteArrayOutputStream(65536);
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
            byte[] b = bo.toByteArray();
            short[] pcm = new short[b.length / 2];
            for (int i = 0; i < pcm.length; i++) {
                pcm[i] = (short) ((b[i * 2] & 0xFF) | (b[i * 2 + 1] << 8));
            }
            return pcm;
        } catch (Throwable t) {
            Logs.add("BEEP", "load " + name + " fail " + t);
            return null;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static short[] gap(int ms) {
        return new short[RATE * ms / 1000];
    }

    private static short[] concat(short[]... parts) {
        int total = 0;
        for (short[] p : parts) total += p.length;
        short[] out = new short[total];
        int pos = 0;
        for (short[] p : parts) {
            System.arraycopy(p, 0, out, pos, p.length);
            pos += p.length;
        }
        return out;
    }

    private static int ms(short[] pcm) {
        return pcm.length * 1000 / RATE;
    }

    // ---------------------------------------------------------------- 合成兜底（仅 assets 缺失时用）

    private static int[][] synthTones(String name) {
        if ("ok".equals(name)) return new int[][]{{1046, 95}, {1568, 150}};
        if ("err".equals(name)) return new int[][]{{494, 140}, {392, 220}};
        if ("arm".equals(name)) return new int[][]{{698, 110}, {0, 70}, {698, 110}};
        if ("heard".equals(name)) return new int[][]{{1318, 28}};
        if ("prompt".equals(name)) return new int[][]{{784, 110}, {0, 60}, {659, 110}, {0, 60}, {523, 170}};
        return new int[][]{{1046, 140}};
    }

    /** 合成正弦音：幅度 0.30 + 指数衰减包络，仅作为 assets 缺失时的兜底；同样走媒体流。 */
    private static void playSynth(String name, int[][] tones) {
        releaseCurrent();
        int total = 0;
        for (int[] t : tones) total += t[1] + 20;
        short[] pcm = new short[RATE * total / 1000 + 1];
        int pos = 0;
        for (int[] t : tones) {
            int n = RATE * t[1] / 1000;
            if (t[0] > 0) {
                double w = 2.0 * Math.PI * t[0] / RATE;
                int fade = Math.min(n / 4, RATE * 8 / 1000);
                for (int i = 0; i < n; i++) {
                    double env = 0.30;
                    if (i < fade) env *= i / (double) fade;
                    else if (i > n - fade) env *= (n - i) / (double) fade;
                    pcm[pos++] = (short) (Math.sin(w * i) * env * 32767);
                }
            } else {
                pos += n;
            }
            pos += RATE * 20 / 1000;
        }
        short[] out = new short[pos];
        System.arraycopy(pcm, 0, out, 0, pos);
        Logs.add("BEEP", name + " synth " + ms(out) + "ms (media stream)");
        AudioTrack tr = null;
        try {
            int min = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            int buf = Math.max(Math.max(min, 4096) * 2, out.length * 2 + 4096);
            tr = new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build())
                    .setAudioFormat(new AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(RATE)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build())
                    .setBufferSizeInBytes(buf)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build();
            if (tr.getState() != AudioTrack.STATE_INITIALIZED) {
                tr.release();
                return;
            }
            tr.write(out, 0, out.length);
            tr.play();
            cur = tr;
            busyUntil = SystemClock.uptimeMillis() + ms(out) + 150;
            bg.removeCallbacks(RELEASER);
            bg.postDelayed(RELEASER, ms(out) + 220);
        } catch (Throwable t) {
            Logs.add("BEEP", name + " synth err " + t);
            if (tr != null) {
                try {
                    tr.release();
                } catch (Throwable ignored) {
                }
            }
        }
    }
}
