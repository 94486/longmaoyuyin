package com.local.dingvoice;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.concurrent.TimeUnit;

/**
 * 调用 su 执行系统命令（关机、息屏、HOME 兜底、亮屏兜底、电量白名单）。
 * v2.3：增加可用性状态（UNKNOWN 未检测 / DENIED 不可用 / GRANTED 可用）、
 *       probe() 申请并检测 Root、execSync() 同步执行（给命令执行器按顺序判断结果）。
 */
public final class Root {
    public static final int UNKNOWN = -1;
    public static final int DENIED = 0;
    public static final int GRANTED = 1;
    public static volatile int state = UNKNOWN;

    public interface Cb {
        void done(boolean ok, String out);
    }

    private Root() {
    }

    public static boolean granted() {
        return state == GRANTED;
    }

    /** 申请 / 检测 Root：执行 `su -c id`（首次会弹授权框，最多等 20 s），按结果置 state。 */
    public static void probe(final Cb cb) {
        exec("id", 20000, new Cb() {
            public void done(boolean ok, String out) {
                state = (ok && out.contains("uid=0")) ? GRANTED : DENIED;
                Logs.add("ROOT", "probe -> " + (state == GRANTED ? "granted" : "denied"));
                if (cb != null) cb.done(state == GRANTED, out);
            }
        });
    }

    public static void exec(final String cmd, final Cb cb) {
        exec(cmd, 6000, cb);
    }

    public static void exec(final String cmd, final long timeoutMs, final Cb cb) {
        new Thread(new Runnable() {
            public void run() {
                boolean ok = false;
                String out = "";
                Process p = null;
                try {
                    p = Runtime.getRuntime().exec(new String[]{"su", "-c", cmd});
                    boolean fin = p.waitFor(timeoutMs, TimeUnit.MILLISECONDS);
                    if (!fin) {
                        p.destroy();
                        out = "timeout";
                    } else {
                        out = read(p.getInputStream());
                        String err = read(p.getErrorStream());
                        if (err.length() > 0) out = (out + " " + err).trim();
                        ok = p.exitValue() == 0;
                    }
                    if (ok) state = GRANTED;
                } catch (Throwable t) {
                    out = String.valueOf(t);
                    if (state == UNKNOWN) state = DENIED;
                } finally {
                    if (p != null) {
                        try {
                            p.destroy();
                        } catch (Throwable ignored) {
                        }
                    }
                }
                Logs.add("ROOT", cmd + " -> " + (ok ? "ok" : "fail") + (out.length() > 0 ? " (" + out + ")" : ""));
                if (cb != null) cb.done(ok, out);
            }
        }, "dv-root").start();
    }

    /** 同步执行：只在非主线程或已知已授权（毫秒级返回）时使用，避免阻塞界面线程。 */
    public static boolean execSync(String cmd, long timeoutMs) {
        boolean ok = false;
        String out = "";
        Process p = null;
        try {
            p = Runtime.getRuntime().exec(new String[]{"su", "-c", cmd});
            boolean fin = p.waitFor(timeoutMs, TimeUnit.MILLISECONDS);
            if (!fin) {
                p.destroy();
                out = "timeout";
            } else {
                out = read(p.getInputStream());
                String err = read(p.getErrorStream());
                if (err.length() > 0) out = (out + " " + err).trim();
                ok = p.exitValue() == 0;
            }
            if (ok) state = GRANTED;
        } catch (Throwable t) {
            out = String.valueOf(t);
            if (state == UNKNOWN) state = DENIED;
        } finally {
            if (p != null) {
                try {
                    p.destroy();
                } catch (Throwable ignored) {
                }
            }
        }
        Logs.add("ROOT", cmd + " -> " + (ok ? "ok" : "fail") + (out.length() > 0 ? " (" + out + ")" : ""));
        return ok;
    }

    private static String read(InputStream in) {
        try {
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[512];
            int n;
            while ((n = in.read(b)) > 0) bo.write(b, 0, n);
            return new String(bo.toByteArray(), "UTF-8").trim();
        } catch (Throwable t) {
            return "";
        }
    }
}
