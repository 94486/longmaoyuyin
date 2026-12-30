package com.local.dingvoice;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

/**
 * 调试用：遍历不同 AudioSource / 通道掩码，各采集 3 秒，输出每通道电平与路由设备。
 * 每个配置在独立线程里跑并用非阻塞 read，单个配置卡死不会拖住其余配置。
 * 结果写入 Logs（tag=PROBE）与 logcat，用于确认 ES7210 多麦阵列在 Android 层的可用采集形态。
 */
public final class Probe {
    public interface Cb {
        void done(String summary);
    }

    private static final int SR = 16000;
    private static final int FRAMES = 1600; // 100ms
    private static final int DUR_MS = 3000;
    private static final long WATCHDOG_MS = 9000;

    private Probe() {
    }

    public static void run(Context ctx, Cb cb) {
        final Context app = ctx.getApplicationContext();
        int[] srcs = {
                MediaRecorder.AudioSource.MIC,
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                MediaRecorder.AudioSource.UNPROCESSED,
        };
        int[] masks = {AudioFormat.CHANNEL_IN_MONO, AudioFormat.CHANNEL_IN_STEREO, 0x03fc};
        int okCount = 0;
        for (final int src : srcs) {
            for (final int mask : masks) {
                final String tag = "src=" + srcName(src) + " mask=0x" + Integer.toHexString(mask);
                final boolean[] ok = {false};
                Thread t = new Thread(new Runnable() {
                    public void run() {
                        ok[0] = probeOne(app, src, mask, tag);
                    }
                }, "dv-probe-cfg");
                t.setDaemon(true);
                t.start();
                try {
                    t.join(WATCHDOG_MS);
                } catch (InterruptedException ignored) {
                }
                if (t.isAlive()) {
                    // 卡死在 native（例如某些 source 的 read/stop 不返回）：放弃该配置继续下一个
                    Logs.add("PROBE", tag + " WATCHDOG timeout (thread stuck, abandoned)");
                } else if (ok[0]) {
                    okCount++;
                }
                sleep(300);
            }
        }
        if (cb != null) cb.done("finished ok=" + okCount);
    }

    private static boolean probeOne(Context ctx, int src, int mask, String tag) {
        AudioRecord r = null;
        try {
            int ch = channelCount(mask);
            int min = AudioRecord.getMinBufferSize(SR, mask, AudioFormat.ENCODING_PCM_16BIT);
            if (min <= 0) {
                Logs.add("PROBE", tag + " getMinBufferSize=" + min);
                return false;
            }
            int buf = Math.max(min * 2, FRAMES * ch * 2 * 4);
            Logs.add("PROBE", tag + " opening ch=" + ch + " min=" + min + " buf=" + buf);
            r = new AudioRecord(src, SR, mask, AudioFormat.ENCODING_PCM_16BIT, buf);
            if (r.getState() != AudioRecord.STATE_INITIALIZED) {
                Logs.add("PROBE", tag + " init fail state=" + r.getState());
                return false;
            }
            String route = "?";
            try {
                AudioDeviceInfo d = r.getRoutedDevice();
                if (d != null) route = "type=" + d.getType() + " id=" + d.getId() + " isSource=" + d.isSource();
            } catch (Throwable ignore) {
            }
            r.startRecording();
            if (r.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                Logs.add("PROBE", tag + " start fail state=" + r.getRecordingState());
                return false;
            }
            short[] pcm = new short[FRAMES * ch];
            double[] sum = new double[ch];
            int[] peak = new int[ch];
            long frames = 0;
            int reads = 0, empties = 0, errs = 0;
            long t0 = System.currentTimeMillis();
            while (System.currentTimeMillis() - t0 < DUR_MS) {
                int n = r.read(pcm, 0, pcm.length, AudioRecord.READ_NON_BLOCKING);
                if (n > 0) {
                    reads++;
                    int f = n / ch;
                    frames += f;
                    for (int i = 0; i < f; i++) {
                        for (int c = 0; c < ch; c++) {
                            int v = pcm[i * ch + c];
                            sum[c] += (double) v * v;
                            int av = Math.abs(v);
                            if (av > peak[c]) peak[c] = av;
                        }
                    }
                } else if (n == 0) {
                    empties++;
                    sleep(20);
                } else {
                    errs++;
                    sleep(20);
                }
            }
            StringBuilder sb = new StringBuilder();
            sb.append(tag).append(" ch=").append(ch).append(" frames=").append(frames)
                    .append(" reads=").append(reads).append(" empty=").append(empties).append(" err=").append(errs)
                    .append(" route[").append(route).append("]").append(" rms=[");
            for (int c = 0; c < ch; c++) {
                double rms = frames > 0 ? Math.sqrt(sum[c] / frames) : 0;
                double db = 20 * Math.log10(Math.max(rms / 32768.0, 1e-7));
                if (c > 0) sb.append(", ");
                sb.append(String.format("%.1f", db));
            }
            sb.append("] peak=[");
            for (int c = 0; c < ch; c++) {
                if (c > 0) sb.append(", ");
                sb.append(peak[c]);
            }
            sb.append("]");
            Logs.add("PROBE", sb.toString());
            try {
                r.stop();
            } catch (Throwable ignore) {
            }
            return true;
        } catch (Throwable t) {
            Logs.add("PROBE", tag + " exception " + t);
            return false;
        } finally {
            if (r != null) {
                try {
                    r.release();
                } catch (Throwable ignore) {
                }
            }
        }
    }

    private static int channelCount(int mask) {
        if (mask == AudioFormat.CHANNEL_IN_MONO) return 1;
        if (mask == AudioFormat.CHANNEL_IN_STEREO) return 2;
        int n = 0;
        for (int i = 0; i < 32; i++) {
            if ((mask & (1 << i)) != 0) n++;
        }
        return Math.max(1, n);
    }

    private static String srcName(int src) {
        switch (src) {
            case MediaRecorder.AudioSource.MIC:
                return "MIC";
            case MediaRecorder.AudioSource.VOICE_RECOGNITION:
                return "VOICE_RECOGNITION";
            case MediaRecorder.AudioSource.UNPROCESSED:
                return "UNPROCESSED";
            default:
                return String.valueOf(src);
        }
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
