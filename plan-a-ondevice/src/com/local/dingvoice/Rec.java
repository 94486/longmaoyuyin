package com.local.dingvoice;

import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;

/**
 * 调试用：按指定采集配置录一段原始音频到 files/rec.wav，并统计每通道电平。
 * 非阻塞 read + 墙钟计时，避免个别 source 的阻塞 read 永不返回。
 */
public final class Rec {
    public interface Cb {
        void done(String msg);
    }

    private static final int SR = 16000;

    // cfg -> {source, mask}
    private static final int[][] CFG = {
            {MediaRecorder.AudioSource.VOICE_RECOGNITION, AudioFormat.CHANNEL_IN_MONO},
            {MediaRecorder.AudioSource.MIC, AudioFormat.CHANNEL_IN_MONO},
            {MediaRecorder.AudioSource.VOICE_RECOGNITION, AudioFormat.CHANNEL_IN_STEREO},
            {MediaRecorder.AudioSource.MIC, AudioFormat.CHANNEL_IN_STEREO},
            {MediaRecorder.AudioSource.UNPROCESSED, AudioFormat.CHANNEL_IN_MONO},
            {MediaRecorder.AudioSource.UNPROCESSED, AudioFormat.CHANNEL_IN_STEREO},
            {MediaRecorder.AudioSource.VOICE_RECOGNITION, 0x03fc},
            {MediaRecorder.AudioSource.MIC, 0x03fc},
            {MediaRecorder.AudioSource.UNPROCESSED, 0x03fc},
    };

    private Rec() {
    }

    public static String cfgDesc(int cfg) {
        if (cfg < 0 || cfg >= CFG.length) return "invalid";
        return "src=" + CFG[cfg][0] + " mask=0x" + Integer.toHexString(CFG[cfg][1]);
    }

    public static String run(Context ctx, int cfg, int sec, Cb cb) {
        if (cfg < 0 || cfg >= CFG.length) {
            String m = "invalid cfg " + cfg;
            if (cb != null) cb.done(m);
            return m;
        }
        final int src = CFG[cfg][0];
        final int mask = CFG[cfg][1];
        final int ch = channelCount(mask);
        String result = "";
        AudioRecord r = null;
        try {
            int min = AudioRecord.getMinBufferSize(SR, mask, AudioFormat.ENCODING_PCM_16BIT);
            if (min <= 0) {
                result = "getMinBufferSize=" + min;
                return result;
            }
            int framesPerRead = 1600;
            int buf = Math.max(min * 2, framesPerRead * ch * 2 * 4);
            r = new AudioRecord(src, SR, mask, AudioFormat.ENCODING_PCM_16BIT, buf);
            if (r.getState() != AudioRecord.STATE_INITIALIZED) {
                result = "init fail state=" + r.getState();
                return result;
            }
            r.startRecording();
            if (r.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                result = "start fail state=" + r.getRecordingState();
                return result;
            }
            ByteArrayOutputStream bo = new ByteArrayOutputStream(SR * ch * 2 * Math.max(1, sec));
            short[] pcm = new short[framesPerRead * ch];
            double[] sum = new double[ch];
            int[] peak = new int[ch];
            long frames = 0;
            int empties = 0;
            long t0 = System.currentTimeMillis();
            while (System.currentTimeMillis() - t0 < sec * 1000L) {
                int n = r.read(pcm, 0, pcm.length, AudioRecord.READ_NON_BLOCKING);
                if (n > 0) {
                    int f = n / ch;
                    frames += f;
                    for (int i = 0; i < n; i++) {
                        short v = pcm[i];
                        int c = i % ch;
                        sum[c] += (double) v * v;
                        int av = Math.abs(v);
                        if (av > peak[c]) peak[c] = av;
                        bo.write(v & 0xFF);
                        bo.write((v >> 8) & 0xFF);
                    }
                } else if (n == 0) {
                    empties++;
                    sleep(15);
                } else {
                    sleep(15);
                }
            }
            try {
                r.stop();
            } catch (Throwable ignore) {
            }
            byte[] data = bo.toByteArray();
            File f = new File(ctx.getFilesDir(), "rec.wav");
            writeWav(f, data, ch, SR);
            StringBuilder sb = new StringBuilder();
            sb.append("cfg=").append(cfg).append(" (").append(cfgDesc(cfg)).append(") ch=").append(ch)
                    .append(" sec=").append(sec).append(" frames=").append(frames).append(" empties=").append(empties)
                    .append(" bytes=").append(data.length).append(" file=").append(f.getAbsolutePath()).append(" rms=[");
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
            result = sb.toString();
            return result;
        } catch (Throwable t) {
            result = "exception " + t;
            return result;
        } finally {
            if (r != null) {
                try {
                    r.release();
                } catch (Throwable ignore) {
                }
            }
            if (cb != null) cb.done(result);
        }
    }

    private static void writeWav(File f, byte[] pcm, int ch, int sr) throws Exception {
        int dataLen = pcm.length;
        long riffLen = 36 + dataLen;
        ByteArrayOutputStream h = new ByteArrayOutputStream(44);
        h.write(new byte[]{'R', 'I', 'F', 'F'});
        le32(h, (int) riffLen);
        h.write(new byte[]{'W', 'A', 'V', 'E'});
        h.write(new byte[]{'f', 'm', 't', ' '});
        le32(h, 16);
        le16(h, 1);
        le16(h, ch);
        le32(h, sr);
        le32(h, sr * ch * 2);
        le16(h, ch * 2);
        le16(h, 16);
        h.write(new byte[]{'d', 'a', 't', 'a'});
        le32(h, dataLen);
        FileOutputStream fo = new FileOutputStream(f);
        try {
            fo.write(h.toByteArray());
            fo.write(pcm);
        } finally {
            fo.close();
        }
    }

    private static void le16(ByteArrayOutputStream o, int v) {
        o.write(v & 0xFF);
        o.write((v >> 8) & 0xFF);
    }

    private static void le32(ByteArrayOutputStream o, int v) {
        o.write(v & 0xFF);
        o.write((v >> 8) & 0xFF);
        o.write((v >> 16) & 0xFF);
        o.write((v >> 24) & 0xFF);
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

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
