package com.local.dingvoice;

import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

/**
 * 采样率探测：对若干候选 sample rate 打开 AudioRecord，测 2 秒内实际收到的帧数与电平，
 * 判断 HAL 是否按请求速率实时送数据（fps ≈ sr 即实时）。
 */
public final class RateTest {
    private static final int[] SRS = {8000, 16000, 44100, 48000, 96000, 128000};
    private static final int[] SRCS = {MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC};

    private RateTest() {
    }

    public static void run(Context ctx) {
        short[] pcm = new short[3200];
        for (int src : SRCS) {
            for (int sr : SRS) {
                AudioRecord r = null;
                try {
                    int min = AudioRecord.getMinBufferSize(sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
                    if (min <= 0) {
                        Logs.add("RATE", "src=" + src + " sr=" + sr + " getMinBufferSize=" + min);
                        continue;
                    }
                    int buf = Math.max(min * 2, 3200 * 2 * 4);
                    r = new AudioRecord(src, sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, buf);
                    if (r.getState() != AudioRecord.STATE_INITIALIZED) {
                        Logs.add("RATE", "src=" + src + " sr=" + sr + " init fail state=" + r.getState());
                        r.release();
                        continue;
                    }
                    r.startRecording();
                    long t0 = System.nanoTime();
                    long frames = 0, reads = 0, peak = 0;
                    double sum = 0;
                    int bad = 0;
                    while (System.nanoTime() - t0 < 2000_000_000L) {
                        int n = r.read(pcm, 0, pcm.length);
                        if (n > 0) {
                            reads++;
                            frames += n;
                            for (int i = 0; i < n; i++) {
                                int v = pcm[i];
                                sum += (double) v * v;
                                int av = Math.abs(v);
                                if (av > peak) peak = av;
                            }
                        } else {
                            bad++;
                            if (bad > 5000) break;
                            try {
                                Thread.sleep(10);
                            } catch (InterruptedException ignored) {
                            }
                        }
                    }
                    double sec = (System.nanoTime() - t0) / 1e9;
                    double db = frames > 0 ? 20 * Math.log10(Math.max(Math.sqrt(sum / frames) / 32768.0, 1e-7)) : 0;
                    Logs.add("RATE", "src=" + src + " sr=" + sr + " sec=" + String.format("%.2f", sec)
                            + " frames=" + frames + " fps=" + Math.round(frames / sec)
                            + " ratio=" + String.format("%.2f", (frames / sec) / sr)
                            + " reads=" + reads + " bad=" + bad
                            + " rms=" + String.format("%.1f", db) + " peak=" + peak);
                } catch (Throwable t) {
                    Logs.add("RATE", "src=" + src + " sr=" + sr + " err " + t);
                } finally {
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
                try {
                    Thread.sleep(200);
                } catch (InterruptedException ignored) {
                }
            }
        }
        Logs.add("RATE", "end");
    }
}
