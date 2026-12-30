package com.local.dingvoice;

import android.content.Context;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.os.Build;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;

/**
 * 可拖动悬浮球：点一下 = 开始/取消聆听；长按 = 打开主界面。
 * 视觉状态直接读 VoiceService 的静态快照（主线程刷新），避免跨进程/广播。
 */
public final class FloatingMic {
    private final Context ctx;
    private final WindowManager wm;
    private final MicView view;
    private final WindowManager.LayoutParams lp;
    private final int screenW, screenH, size;
    private final Prefs prefs;
    private boolean shown;

    public FloatingMic(Context c) {
        ctx = c;
        prefs = new Prefs(c);
        wm = (WindowManager) c.getSystemService(Context.WINDOW_SERVICE);
        DisplayMetrics dm = c.getResources().getDisplayMetrics();
        screenW = dm.widthPixels;
        screenH = dm.heightPixels;
        size = dp(c, 56);
        view = new MicView(c);
        lp = new WindowManager.LayoutParams(size, size,
                Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                        : WindowManager.LayoutParams.TYPE_PHONE,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
                        | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        int[] saved = prefs.ballPos();
        if (saved != null) {
            lp.x = Math.max(0, Math.min(screenW - size, saved[0]));
            lp.y = Math.max(0, Math.min(screenH - size, saved[1]));
        } else {
            lp.x = screenW - size - dp(c, 4);
            lp.y = screenH / 2 - size / 2;
        }
    }

    public void show() {
        if (shown) return;
        if (!Settings.canDrawOverlays(ctx)) {
            Logs.add("BALL", "no overlay permission, skip");
            return;
        }
        try {
            wm.addView(view, lp);
            shown = true;
            Logs.add("BALL", "shown at " + lp.x + "," + lp.y);
        } catch (Throwable t) {
            Logs.add("BALL", "add fail " + t);
        }
    }

    public void hide() {
        if (!shown) return;
        try {
            wm.removeView(view);
        } catch (Throwable ignored) {
        }
        shown = false;
    }

    public boolean isShown() {
        return shown;
    }

    public void destroy() {
        hide();
    }

    public void refresh() {
        if (shown) view.invalidate();
    }

    static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    private final class MicView extends View {
        private final Paint bg = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fg = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final int slop;
        private float downRawX, downRawY;
        private int startLpX, startLpY;
        private boolean dragging;
        private long downAt;

        MicView(Context c) {
            super(c);
            fg.setColor(0xFFFFFFFF);
            ring.setColor(0xFFFFFFFF);
            ring.setStyle(Paint.Style.STROKE);
            ring.setStrokeWidth(dp(c, 3));
            slop = dp(c, 10);
        }

        @Override
        protected void onDraw(Canvas cv) {
            float w = getWidth(), h = getHeight();
            float cx = w / 2f, cy = h / 2f;
            float rad = Math.min(w, h) / 2f - dp(getContext(), 2);
            int state = VoiceService.sState;
            long now = SystemClock.uptimeMillis();
            ring.setColor(0xFFFFFFFF);
            ring.setStrokeWidth(dp(getContext(), 3));
            if (state == VoiceService.ST_LISTEN) {
                bg.setColor(0xEE1E88E5);
            } else if (state == VoiceService.ST_CONFIRM) {
                bg.setColor(0xEEE53935);
            } else {
                bg.setColor(VoiceService.sEngineReady ? 0xB23A3A3A : 0xB2777777);
            }
            cv.drawCircle(cx, cy, rad, bg);

            if (state == VoiceService.ST_LISTEN && VoiceService.sListenUntil > now) {
                long total = Math.max(1000L, VoiceService.sListenUntil - VoiceService.sListenStart);
                float frac = (VoiceService.sListenUntil - now) / (float) total;
                frac = Math.max(0f, Math.min(1f, frac));
                RectF r = new RectF(cx - rad + dp(getContext(), 3), cy - rad + dp(getContext(), 3),
                        cx + rad - dp(getContext(), 3), cy + rad - dp(getContext(), 3));
                cv.drawArc(r, -90f, 360f * frac, false, ring);
            }

            // v2.4 反馈 ①：LISTEN 中检测到人声 → 内圈白色「正在听」脉冲（450 ms 淡出）
            if (state == VoiceService.ST_LISTEN) {
                long age = now - VoiceService.sSpeechAt;
                if (age >= 0 && age < 450) {
                    int a = (int) (255 * (1f - 0.45f * age / 450f));
                    ring.setColor((Math.max(0, a) << 24) | 0xFFFFFF);
                    ring.setStrokeWidth(dp(getContext(), 2));
                    RectF r2 = new RectF(cx - rad + dp(getContext(), 8), cy - rad + dp(getContext(), 8),
                            cx + rad - dp(getContext(), 8), cy + rad - dp(getContext(), 8));
                    cv.drawArc(r2, -90f, 360f, false, ring);
                }
            }

            // v2.4 反馈 ②：收到/成功/失败/轻提示 → 外圈彩色闪环（1 绿 / 2 红 / 3 白 / 4 琥珀，450 ms 淡出）
            int fk = VoiceService.sFlashKind;
            long fage = now - VoiceService.sFlashAt;
            if (fk != 0 && fage >= 0 && fage < 450) {
                int a = (int) (255 * (1f - fage / 450f));
                int col = fk == 1 ? 0x4CAF50 : (fk == 2 ? 0xFF5252 : (fk == 4 ? 0xFFC107 : 0xFFFFFF));
                fg.setStyle(Paint.Style.STROKE);
                fg.setColor((Math.max(0, a) << 24) | (col & 0xFFFFFF));
                fg.setStrokeWidth(dp(getContext(), 4));
                cv.drawCircle(cx, cy, rad, fg);
                fg.setColor(0xFFFFFFFF);
                fg.setStyle(Paint.Style.FILL);
            }

            // 简单麦克风图形
            float u = rad * 0.30f;
            fg.setStyle(Paint.Style.FILL);
            cv.drawRoundRect(new RectF(cx - u * 0.62f, cy - u * 1.35f, cx + u * 0.62f, cy + u * 0.30f),
                    u * 0.62f, u * 0.62f, fg);
            fg.setStyle(Paint.Style.STROKE);
            fg.setStrokeWidth(dp(getContext(), 2));
            cv.drawArc(new RectF(cx - u, cy - u * 0.80f, cx + u, cy + u * 0.80f), 0f, 180f, false, fg);
            cv.drawLine(cx, cy + u * 0.80f, cx, cy + u * 1.30f, fg);
            cv.drawLine(cx - u * 0.55f, cy + u * 1.30f, cx + u * 0.55f, cy + u * 1.30f, fg);
        }

        @Override
        public boolean onTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downRawX = e.getRawX();
                    downRawY = e.getRawY();
                    startLpX = lp.x;
                    startLpY = lp.y;
                    dragging = false;
                    downAt = SystemClock.uptimeMillis();
                    return true;
                case MotionEvent.ACTION_MOVE:
                    float dx = e.getRawX() - downRawX;
                    float dy = e.getRawY() - downRawY;
                    if (!dragging && (Math.abs(dx) > slop || Math.abs(dy) > slop)) {
                        dragging = true;
                    }
                    if (dragging) {
                        lp.x = Math.max(0, Math.min(screenW - size, startLpX + Math.round(dx)));
                        lp.y = Math.max(0, Math.min(screenH - size, startLpY + Math.round(dy)));
                        try {
                            wm.updateViewLayout(view, lp);
                        } catch (Throwable ignored) {
                        }
                    }
                    return true;
                case MotionEvent.ACTION_UP:
                case MotionEvent.ACTION_CANCEL:
                    if (dragging) {
                        // 松手吸附到最近的左右边缘，并记住位置
                        int edge = dp(getContext(), 4);
                        lp.x = (lp.x + size / 2f < screenW / 2f) ? edge : screenW - size - edge;
                        lp.y = Math.max(edge, Math.min(screenH - size - edge, lp.y));
                        try {
                            wm.updateViewLayout(view, lp);
                        } catch (Throwable ignored) {
                        }
                        prefs.setBallPos(lp.x, lp.y);
                        Logs.add("BALL", "moved to " + lp.x + "," + lp.y);
                    } else {
                        long dt = SystemClock.uptimeMillis() - downAt;
                        if (dt >= 600) {
                            openMain();
                        } else {
                            VoiceService.sendAction(ctx, VoiceService.ACTION_TAP);
                        }
                    }
                    return true;
                default:
                    return super.onTouchEvent(e);
            }
        }

        private void openMain() {
            try {
                Intent i = new Intent(ctx, MainActivity.class);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                ctx.startActivity(i);
            } catch (Throwable t) {
                Logs.add("BALL", "open main fail " + t);
            }
        }
    }
}
