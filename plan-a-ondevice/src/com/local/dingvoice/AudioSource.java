package com.local.dingvoice;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Process;

import java.io.File;
import java.io.FileOutputStream;

/**
 * 16k 单声道 PCM16 采集线程，100ms 一帧。
 *
 * 本机（叮当 / MT8167 + ES7210 麦克风阵列）的 VOICE_RECOGNITION 通路有 BUG：
 * 以 16k 单声道打开后，HAL 实际返回的是 8 路 TDM 交错流（每路 16k，共约 128k 样本/秒），
 * 依次对应相位 0..7；其中相位 0..5 是 6 路麦克风信号，6/7 为空。把交错流当单声道直接喂给
 * KWS 会变成约 8 倍速语音，永远无法命中。
 * 因此这里按 8 路解交织，只取第 3 路作为真实 16k 实时流。
 * 若后续某台设备 HAL 正常（fps ≈ 16000），则自动退回直通模式。
 *
 * v1.5 前级（只作用于送给 KWS 的样本，LVL/db 仍是原始电平）：
 *   六路平均/选路实测无收益（各麦相关 0.96~0.99，平均后 SNR 仅 +0.1 dB），仍取单路；
 *   改用"峰值包络 AGC + 限幅"：对峰值低于 -12 dBFS 的远场小声最多提升 +32 dB（4 s 慢释放），
 *   够响的输入原样直通；v2.3 远场实验（dev_test/farfield_exp*.py）把目标 -15→-12 dBFS、
 *   上限 +22→+32 dB、释放 2→4 s：低电平远场召回 5 dB SNR 50→64/77、0 dB SNR 27→39/77，
 *   近场带噪持平（-3~-5 dBFS 峰值以内不改样本，停顿段不再把底噪抬到目标电平）。
 *
 * v1.6 诊断：保留最近 4 s 的 AGC 前原始单声道样本（环形缓冲），误触发时由 VoiceService 落盘 3 s WAV 供事后分析。
 *
 * v2.5 oneshot 预缓存：另存最近 1 s 的 AGC 后（KWS 前）样本到 ringA；唤醒命中后由
 * requestReplay(ms) 请求把最近 500 ms 回溯重放给 KWS（每帧最多补喂 2 个 50 ms 帧，避免录音缓冲堆积），
 * 这样「龙猫龙猫 打开设置」一口气说完时，唤醒词之后被 KWS reset 丢掉的那半句命令能补回来。
 */
public final class AudioSource {
    public interface Sink {
        void onFrame(float[] samples, int n, float rms, float db);

        /** v2.5 oneshot：回溯重放的音频帧（AGC 后、与 onFrame 同一分布，长度可能 < FRAME 仅最后一帧）。 */
        void onReplay(float[] samples, int n);

        void onError(String msg);
    }

    public static final int SAMPLE_RATE = 16000;
    /**
     * 帧长（样本）：v2.4 由 1600（100 ms）改为 800（50 ms）。
     * 唤醒/命令命中后平均要等半帧才被解出，50 ms 帧把这段缓冲等待从 ~50 ms 降到 ~25 ms。
     * 注意：sherpa JNI acceptWaveform 按传入数组的 length 取样本（不看 n），所以交给
     * onFrame / KWS 的必须是长度恰为 FRAME 的独立数组（见 loop 里的 fr），累积缓冲 f 只作内部暂存。
     */
    public static final int FRAME = 800;
    /** 交错路数（TDM 槽位数）。 */
    private static final int INTERLEAVE = 8;
    /** 选取的相位：0..5 为 6 路麦克风，实测相位 3 对唤醒词最稳。 */
    private static final int PICK_PHASE = 3;
    /** KWS 前级（峰值包络 AGC）：峰值低于 PRE_TARGET_DB 时最多提升 PRE_MAX_DB，释放时间 4 s（v2.3）。 */
    private static final float PRE_TARGET_DB = -12f;
    private static final float PRE_MAX_DB = 32f;
    private static final int PRE_BLOCK = 160; // 10 ms
    private static final float PRE_REL_COEF = (float) Math.exp(-PRE_BLOCK / (4.0 * SAMPLE_RATE));
    private static final int RAW_FRAME = FRAME * INTERLEAVE;
    /** 诊断环形缓冲：最近 4 s 的 AGC 前原始样本。 */
    private static final int RING_SEC = 4;
    /** v2.5 oneshot 预缓存：最近 1 s 的 AGC 后样本（仅音频线程读写，无需加锁）。 */
    public static final int AGC_RING_SEC = 1;
    /** 每帧最多补喂的 50 ms 回溯帧数（2 帧 ≈ 42 ms 额外解码，5 帧内还完 500 ms，录音缓冲不会溢出）。 */
    private static final int REPLAY_PER_FRAME = 2;

    private final Sink sink;
    private volatile boolean running;
    private Thread thread;
    private AudioRecord rec;
    /** 前级峰值包络（仅音频线程访问）。 */
    private float preEnv;
    private final Object ringLock = new Object();
    private final short[] ring = new short[SAMPLE_RATE * RING_SEC];
    private int ringPos;
    private final float[] ringA = new float[SAMPLE_RATE * AGC_RING_SEC];
    private int ringAPos;
    /** v2.5：oneshot 回溯请求（待重放样本数），主线程写、音频线程消费。 */
    private volatile int replayReq;

    public AudioSource(Sink s) {
        sink = s;
    }

    public synchronized void start() {
        if (running) return;
        running = true;
        thread = new Thread(new Runnable() {
            public void run() {
                loop();
            }
        }, "dv-audio");
        thread.start();
    }

    public synchronized void stop() {
        if (!running) return;
        running = false;
        Thread t = thread;
        thread = null;
        if (t != null) {
            try {
                t.join(700);
            } catch (InterruptedException ignored) {
            }
        }
        releaseRec();
    }

    public boolean isRunning() {
        return running;
    }

    /**
     * v2.5 oneshot：请求把最近 ms 毫秒（AGC 后、KWS 前）的音频回溯重放给 KWS。
     * 在音频线程下一次出帧时快照，之后每帧最多补喂 REPLAY_PER_FRAME 帧；上限 AGC_RING_SEC 秒。
     */
    public void requestReplay(int ms) {
        int n = Math.max(0, Math.min(ms, AGC_RING_SEC * 1000)) * SAMPLE_RATE / 1000;
        if (n > 0) replayReq = n;
    }

    private void releaseRec() {
        AudioRecord r = rec;
        rec = null;
        if (r != null) {
            try {
                r.stop();
            } catch (Throwable ignored) {
            }
            try {
                r.release();
            } catch (Throwable ignored) {
            }
        }
    }

    @SuppressLint("MissingPermission")
    private AudioRecord open() {
        int min = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (min <= 0) min = FRAME * 2 * 2;
        int buf = Math.max(min * 2, RAW_FRAME * 2 * 4);
        int[] sources = {MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC};
        for (int src : sources) {
            try {
                AudioRecord r = new AudioRecord(src, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT, buf);
                if (r.getState() == AudioRecord.STATE_INITIALIZED) {
                    Logs.add("AUD", "open src=" + (src == MediaRecorder.AudioSource.VOICE_RECOGNITION ? "VOICE_RECOGNITION" : "MIC")
                            + " buf=" + buf + " deint=" + INTERLEAVE + "/" + PICK_PHASE
                            + " pre=peakAgc(-" + (int) -PRE_TARGET_DB + "dB,+" + (int) PRE_MAX_DB + "dB,rel4s)");
                    return r;
                }
                Logs.add("AUD", "init failed src=" + src + " state=" + r.getState());
                r.release();
            } catch (Throwable t) {
                Logs.add("AUD", "open exception src=" + src + " " + t);
            }
        }
        return null;
    }

    private void loop() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO);
        short[] raw = new short[RAW_FRAME + 8];
        // v2.4：按最坏情况（一次 read 最多 RAW_FRAME 个非交错样本 + 上一轮残留 < FRAME）分配，
        // 不再依赖 RAW_FRAME 恰为 FRAME 整数倍（旧 100 ms 帧恰好整除才没暴露）。
        float[] f = new float[RAW_FRAME + FRAME + 16];
        // 交给 sink / KWS 的定长帧：JNI 按数组 length 取样本，必须恰好 FRAME（v2.4 修复）
        float[] fr = new float[FRAME];
        // v2.5 oneshot 回溯：快照缓冲（最多 1 s）+ 独立定长帧（最后一帧不足 FRAME 时仍传长度 FRAME 的数组）
        float[] rp = new float[SAMPLE_RATE * AGC_RING_SEC];
        float[] frR = new float[FRAME];
        int rpPos = 0, rpLen = 0;
        int errCount = 0;
        while (running) {
            AudioRecord r = open();
            if (r == null) {
                sink.onError("AudioRecord init failed");
                sleep(1000);
                continue;
            }
            rec = r;
            try {
                r.startRecording();
            } catch (Throwable t) {
                Logs.add("AUD", "startRecording fail " + t);
                releaseRec();
                sleep(500);
                continue;
            }
            // 设备侧交错解复用：第一轮先按 8 路解交织测量实际速率，判断 HAL 是否异常
            boolean deint = true;
            preEnv = 0f;
            synchronized (ringLock) { ringPos = 0; java.util.Arrays.fill(ring, (short) 0); }
            java.util.Arrays.fill(ringA, 0f);
            ringAPos = 0;
            replayReq = 0;
            rpPos = 0;
            rpLen = 0;
            int phase = 0;
            int outN = 0;
            double sum = 0;
            long rateT0 = System.nanoTime();
            long rateRaw = 0;
            boolean rateChecked = false;
            while (running) {
                int n;
                try {
                    n = r.read(raw, 0, RAW_FRAME);
                } catch (Throwable t) {
                    n = -100;
                }
                if (n <= 0) {
                    if (n == 0 && outN == 0 && !rateChecked) {
                        // 非阻塞/瞬时返回，忽略少量空读
                    }
                    if (n < 0 || ++errCount > 200) {
                        sink.onError("read " + n);
                        break;
                    }
                    sleep(10);
                    continue;
                }
                errCount = 0;
                if (!rateChecked) {
                    rateRaw += n;
                    long dt = System.nanoTime() - rateT0;
                    if (dt >= 1000_000_000L) {
                        double fps = rateRaw / (dt / 1e9);
                        deint = fps > SAMPLE_RATE * 2.0;   // 远超 16k 即为交错流
                        rateChecked = true;
                        Logs.add("AUD", "in-rate=" + Math.round(fps) + " deint=" + deint);
                    }
                }
                if (deint) {
                    for (int i = 0; i < n; i++) {
                        if (((phase + i) & (INTERLEAVE - 1)) == PICK_PHASE) {
                            f[outN++] = raw[i] / 32768f;
                            sum += (double) raw[i] * raw[i];
                        }
                    }
                    phase = (phase + n) & (INTERLEAVE - 1);
                } else {
                    for (int i = 0; i < n; i++) {
                        f[outN++] = raw[i] / 32768f;
                        sum += (double) raw[i] * raw[i];
                    }
                }
                while (outN >= FRAME) {
                    float rms = (float) (Math.sqrt(sum / FRAME) / 32768.0);
                    float db = (float) (20.0 * Math.log10(Math.max(rms, 1e-6)));
                    preProcess(f, FRAME);
                    // v2.5：AGC 后样本写入 1 s 预缓存环（供 oneshot 回溯）
                    for (int i = 0; i < FRAME; i++) {
                        ringA[ringAPos] = f[i];
                        ringAPos++;
                        if (ringAPos >= ringA.length) ringAPos = 0;
                    }
                    System.arraycopy(f, 0, fr, 0, FRAME);
                    // v2.5 oneshot：唤醒命中后主线程 requestReplay → 此处快照最近 want 个样本并分帧补喂
                    int rq = replayReq;
                    if (rq > 0) {
                        replayReq = 0;
                        int want = Math.min(rq, ringA.length);
                        int start = ringAPos - want;
                        if (start < 0) start += ringA.length;
                        for (int i = 0; i < want; i++) {
                            int idx = start + i;
                            if (idx >= ringA.length) idx -= ringA.length;
                            rp[i] = ringA[idx];
                        }
                        rpLen = want;
                        rpPos = 0;
                    }
                    for (int k = 0; k < REPLAY_PER_FRAME && rpPos < rpLen; k++) {
                        int m = Math.min(FRAME, rpLen - rpPos);
                        System.arraycopy(rp, rpPos, frR, 0, m);
                        sink.onReplay(frR, m);
                        rpPos += m;
                    }
                    sink.onFrame(fr, FRAME, rms, db);
                    outN -= FRAME;
                    if (outN > 0) System.arraycopy(f, FRAME, f, 0, outN);
                    sum = 0;
                    for (int i = 0; i < outN; i++) {
                        double v = f[i] * 32768.0;
                        sum += v * v;
                    }
                }
            }
            releaseRec();
            if (running) sleep(errCount > 0 ? 300 : 100);
        }
    }

    /**
     * KWS 前级（v2.3 参数）：每 10 ms 取块峰值，包络瞬时跟峰、4 s 释放；
     * 提升量 = clamp(PRE_TARGET_DB(-12) - 峰值dB, 0, 32)。本来够响（提升 ≤0.05 dB）则整块直通，
     * 不改变样本；提升后限幅 ±0.99 防过冲。离线验证见 model_eval.md §16。
     */
    private void preProcess(float[] f, int n) {
        for (int off = 0; off < n; off += PRE_BLOCK) {
            int end = Math.min(off + PRE_BLOCK, n);
            float bp = 0f;
            synchronized (ringLock) {
                for (int i = off; i < end; i++) {
                    float v = f[i];
                    float a = v < 0f ? -v : v;
                    if (a > bp) bp = a;
                    ring[ringPos] = (short) (v * 32767f);
                    ringPos++;
                    if (ringPos >= ring.length) ringPos = 0;
                }
            }
            preEnv = Math.max(bp, preEnv * PRE_REL_COEF);
            float mk = PRE_TARGET_DB - 20f * (float) Math.log10(preEnv + 1e-9f);
            if (mk < 0f) mk = 0f;
            else if (mk > PRE_MAX_DB) mk = PRE_MAX_DB;
            if (mk <= 0.05f) continue;
            float g = (float) Math.pow(10.0, mk / 20.0);
            for (int i = off; i < end; i++) {
                float v = f[i] * g;
                if (v > 0.99f) v = 0.99f;
                else if (v < -0.99f) v = -0.99f;
                f[i] = v;
            }
        }
    }

    /** 最近 sec 秒（AGC 前）的 {峰值dBFS, RMS dBFS}；无数据返回 {-120,-120}。 */
    public float[] recentStats(int sec) {
        int want = Math.min(sec * SAMPLE_RATE, ring.length);
        long sum = 0;
        int peak = 0;
        synchronized (ringLock) {
            for (int i = 0; i < want; i++) {
                int idx = ringPos - want + i;
                if (idx < 0) idx += ring.length;
                int v = ring[idx];
                sum += (long) v * v;
                int a = v < 0 ? -v : v;
                if (a > peak) peak = a;
            }
        }
        if (want <= 0) return new float[]{-120f, -120f};
        float rms = (float) Math.sqrt((double) sum / want) / 32768f;
        float pk = peak / 32768f;
        return new float[]{(float) (20.0 * Math.log10(Math.max(pk, 1e-6))),
                (float) (20.0 * Math.log10(Math.max(rms, 1e-6)))};
    }

    /** 把最近 sec 秒（AGC 前）原始样本写成 16k/mono/16bit WAV；失败返回 false。 */
    public boolean dumpRecentWav(File out, int sec) {
        int want = Math.min(sec * SAMPLE_RATE, ring.length);
        short[] buf = new short[want];
        synchronized (ringLock) {
            for (int i = 0; i < want; i++) {
                int idx = ringPos - want + i;
                if (idx < 0) idx += ring.length;
                buf[i] = ring[idx];
            }
        }
        FileOutputStream fo = null;
        try {
            File dir = out.getParentFile();
            if (dir != null && !dir.exists()) dir.mkdirs();
            fo = new FileOutputStream(out);
            byte[] h = new byte[44];
            int dataLen = want * 2;
            h[0] = 'R'; h[1] = 'I'; h[2] = 'F'; h[3] = 'F';
            putInt(h, 4, 36 + dataLen);
            h[8] = 'W'; h[9] = 'A'; h[10] = 'V'; h[11] = 'E';
            h[12] = 'f'; h[13] = 'm'; h[14] = 't'; h[15] = ' ';
            putInt(h, 16, 16); putShort(h, 20, 1); putShort(h, 22, 1);
            putInt(h, 24, SAMPLE_RATE); putInt(h, 28, SAMPLE_RATE * 2);
            putShort(h, 32, 2); putShort(h, 34, 16);
            h[36] = 'd'; h[37] = 'a'; h[38] = 't'; h[39] = 'a';
            putInt(h, 40, dataLen);
            fo.write(h);
            byte[] b = new byte[dataLen];
            for (int i = 0; i < want; i++) {
                short v = buf[i];
                b[i * 2] = (byte) (v & 0xff);
                b[i * 2 + 1] = (byte) ((v >> 8) & 0xff);
            }
            fo.write(b);
            fo.flush();
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            if (fo != null) try { fo.close(); } catch (Throwable ignored) {}
        }
    }

    private static void putInt(byte[] b, int off, int v) {
        b[off] = (byte) (v & 0xff); b[off + 1] = (byte) ((v >> 8) & 0xff);
        b[off + 2] = (byte) ((v >> 16) & 0xff); b[off + 3] = (byte) ((v >> 24) & 0xff);
    }

    private static void putShort(byte[] b, int off, int v) {
        b[off] = (byte) (v & 0xff); b[off + 1] = (byte) ((v >> 8) & 0xff);
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
