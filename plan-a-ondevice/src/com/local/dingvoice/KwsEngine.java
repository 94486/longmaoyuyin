package com.local.dingvoice;

import android.content.Context;

import com.k2fsa.sherpa.onnx.FeatureConfig;
import com.k2fsa.sherpa.onnx.KeywordSpotter;
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig;
import com.k2fsa.sherpa.onnx.KeywordSpotterResult;
import com.k2fsa.sherpa.onnx.OnlineModelConfig;
import com.k2fsa.sherpa.onnx.OnlineStream;
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig;

/**
 * sherpa-onnx KWS 封装（模型与关键词表都在 APK assets/model/ 下）。
 * 所有关键词（唤醒词 + 命令词）共用一份模型，命中后回调解出的 id（@ 后面的部分）。
 */
public final class KwsEngine {
    public interface Listener {
        /** replay=true 表示这是 oneshot 回溯重放的帧（VoiceService 用它过滤重复的 wake 命中）。 */
        void onKeyword(String id, String raw, boolean replay);
    }

    /**
     * v2.5 KWS 通道独立增益（dB）：原厂 aiKwsFrontend.json 的 digitalGainInDbForKws=6.0 只加在唤醒通道、
     * 与 ASR 通道分开。A 方案全链路只有 KWS 一路，前级 peakAgc 已把远场峰值拉到 -12 dBFS，
     * 这里保守取 +3 dB（峰值约 -9 dBFS，不削波），统一在 feed() 里施加（live 与 oneshot 回溯帧同样生效）。
     */
    public static final float KWS_GAIN_DB = 3.0f;
    private static final float KWS_GAIN = (float) Math.pow(10.0, KWS_GAIN_DB / 20.0);
    private static final float KWS_CLIP = 0.99f;

    private static final String DIR = "model/";
    private static final String ENC = DIR + "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx";
    private static final String DEC = DIR + "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx";
    private static final String JOI = DIR + "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx";
    private static final String TOK = DIR + "tokens.txt";
    private static final String KWF = DIR + "keywords.txt";

    private KeywordSpotter spotter;
    private OnlineStream stream;
    private volatile boolean ready;
    private Listener listener;
    /** 复用定长增益缓冲（仅音频线程调用 feed，长度恰为 FRAME）。 */
    private float[] gainBuf;

    // CPU 占用观测：每 ~20 秒（200 帧 × 100ms 音频）往 logcat 打一行 PERF
    private long perfNanos;
    private long perfWall0;
    private int perfFrames;

    public boolean isReady() {
        return ready;
    }

    /** 同步加载（调用方放在后台线程），失败返回 false 并写日志。 */
    public synchronized boolean load(Context ctx, float threshold, float score, Listener l) {
        release();
        long t0 = System.currentTimeMillis();
        try {
            FeatureConfig feat = new FeatureConfig();
            feat.setSampleRate(16000);
            feat.setFeatureDim(80);
            feat.setDither(0f);

            OnlineTransducerModelConfig tr = new OnlineTransducerModelConfig();
            tr.setEncoder(ENC);
            tr.setDecoder(DEC);
            tr.setJoiner(JOI);

            OnlineModelConfig mc = new OnlineModelConfig();
            mc.setTransducer(tr);
            mc.setTokens(TOK);
            mc.setNumThreads(2);
            mc.setProvider("cpu");
            mc.setDebug(false);
            mc.setModelType("zipformer2");

            KeywordSpotterConfig cfg = new KeywordSpotterConfig();
            cfg.setFeatConfig(feat);
            cfg.setModelConfig(mc);
            cfg.setMaxActivePaths(10);   // v1.9：8 → 10，提升快读/慢读/停顿/口音下的唤醒召回
            cfg.setKeywordsFile(KWF);
            cfg.setKeywordsScore(score);
            cfg.setKeywordsThreshold(threshold);
            cfg.setNumTrailingBlanks(1);

            listener = l;
            spotter = new KeywordSpotter(ctx.getAssets(), cfg);
            stream = spotter.createStream("");
            perfNanos = 0;
            perfFrames = 0;
            perfWall0 = System.nanoTime();
            ready = true;
            Logs.add("KWS", "model loaded in " + (System.currentTimeMillis() - t0) + "ms paths=" + cfg.getMaxActivePaths()
                    + " threads=2 gain=+" + KWS_GAIN_DB + "dB");
            return true;
        } catch (Throwable t) {
            Logs.add("KWS", "load fail: " + t);
            release();
            return false;
        }
    }

    /** 音频线程调用：喂入 16k 单声道 float 采样（[-1,1]）。 */
    public void feed(float[] samples, int n) {
        feed(samples, n, false);
    }

    /** v2.5：replay=true 为 oneshot 回溯帧（与 live 帧走同一增益/解码路径，仅回调里带标记）。 */
    public void feed(float[] samples, int n, boolean replay) {
        KeywordSpotter sp = spotter;
        OnlineStream st = stream;
        if (!ready || sp == null || st == null || n <= 0 || samples == null) return;
        long t0 = System.nanoTime();
        // 防御：JNI acceptWaveform 按数组 length 取样本，数组比 n 长会把多余样本一起喂进去；
        // 同时在这里统一施加 KWS 通道增益并限幅（不修改调用方数组）。
        float[] x;
        if (n == AudioSource.FRAME) {
            if (gainBuf == null) gainBuf = new float[n];
            x = gainBuf;
        } else {
            x = new float[n];
        }
        for (int i = 0; i < n; i++) {
            float v = samples[i] * KWS_GAIN;
            if (v > KWS_CLIP) v = KWS_CLIP;
            else if (v < -KWS_CLIP) v = -KWS_CLIP;
            x[i] = v;
        }
        try {
            st.acceptWaveform(x, 16000);
            int guard = 0;
            while (ready && sp.isReady(st) && guard++ < 8) {
                sp.decode(st);
                KeywordSpotterResult r = sp.getResult(st);
                String kw = r == null ? null : r.getKeyword();
                if (kw != null && kw.length() > 0) {
                    sp.reset(st);
                    String id = kw;
                    int at = kw.lastIndexOf('@');
                    if (at >= 0) id = kw.substring(at + 1).trim();
                    int sep = id.indexOf("__");   // phrase 写作 "id__中文说法"
                    if (sep > 0) id = id.substring(0, sep);
                    Listener l = listener;
                    if (l != null) l.onKeyword(id, kw, replay);
                }
            }
        } catch (Throwable t) {
            Logs.add("KWS", "feed err: " + t);
        } finally {
            perfNanos += System.nanoTime() - t0;
            // v2.4：50 ms 帧 → 400 帧仍对应 ~20 s 音频，保持 PERF 日志节奏不变
            if (++perfFrames >= 400) {
                long wall = Math.max(1L, System.nanoTime() - perfWall0);
                android.util.Log.i("DingVoice", String.format(
                        "PERF kws avg=%.1fms/frame util=%.0f%%",
                        perfNanos / 1e6 / perfFrames, 100.0 * perfNanos / wall));
                perfNanos = 0;
                perfFrames = 0;
                perfWall0 = System.nanoTime();
            }
        }
    }

    public synchronized void release() {
        ready = false;
        listener = null;
        if (stream != null) {
            try {
                stream.release();
            } catch (Throwable ignored) {
            }
            stream = null;
        }
        if (spotter != null) {
            try {
                spotter.release();
            } catch (Throwable ignored) {
            }
            spotter = null;
        }
    }
}
