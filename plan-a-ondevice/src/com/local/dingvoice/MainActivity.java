package com.local.dingvoice;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

/**
 * 主界面（v2.8 视觉改版）：
 *   顶部渐变 Hero（应用图标 + 标题 + 版本徽标 + 作者 + 实时状态胶囊 + 电平条）
 *   左栏：安装引导（全部完成后自动收起，可点标题展开）/ 运行状态（指标磁贴 + 最近命中）/ 语音控制 / 三个操作按钮
 *   右栏：指令表（按分类分组、每条命令一枚标签胶囊）/ 识别日志（深色终端面板）
 * 全部仍为原生 View 代码构建（无 AndroidX / 无 XML 布局），逻辑与 v2.7 一致。
 */
public final class MainActivity extends Activity {
    private static final String VER = "v2.8";
    private static final String AUTHOR = "略懂的大龙猫";

    // ---- 配色：墨青 + 琥珀点缀，浅灰蓝底 ----
    private static final int C_BG_TOP = 0xFFF7FAFC;
    private static final int C_BG_BOT = 0xFFE9F0F6;
    private static final int C_CARD = 0xFFFFFFFF;
    private static final int C_TILE = 0xFFF5F8FB;
    private static final int C_TEXT = 0xFF0F1B2A;
    private static final int C_SUB = 0xFF64748B;
    private static final int C_PRIMARY = 0xFF0F766E;
    private static final int C_PRIMARY_L = 0xFFE4F3F0;
    private static final int C_ACCENT = 0xFFD97706;
    private static final int C_OK = 0xFF16A34A;
    private static final int C_ERR = 0xFFDC2626;
    private static final int C_WARN = 0xFFD97706;
    private static final int C_LINE = 0xFFE4EBF2;

    private static final Typeface TF_MED = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private static final Typeface TF_MONO = Typeface.MONOSPACE;

    /** 安装引导项：0 录音 1 悬浮窗 2 写设置 3 电池白名单 4 设备管理器 5 Root。 */
    private static final String[] G_NAME = {"录音权限", "悬浮窗", "修改系统设置", "电池白名单", "设备管理器", "Root 权限"};
    private static final String[] G_DESC = {"· 语音控制必需", "· 悬浮球（可选）", "· 调亮度必需", "· 防后台被停",
            "· 无 root 时息屏（可选）", "· 关机/息屏兜底（可选）"};
    private static final String[] G_ACT = {"授权", "去开启", "去开启", "去加入", "去激活", "申请"};

    private Prefs prefs;
    private CommandRegistry reg;

    // Hero
    private TextView tvStateChip, tvHeroLevel;
    private View vStateDot;
    private ProgressBar pbLevel;
    // 状态磁贴
    private TextView tvValService, tvValModel, tvValAudio, tvValMic;
    private TextView tvValState, tvValLevel, tvValRoot, tvValPerm;
    private TextView tvLastHit, tvErr, tvLogs;
    // 安装引导
    private LinearLayout guideBody;
    private TextView tvGuideTitle, tvGuideHint;
    private final TextView[] gItem = new TextView[6];
    private final View[] gDot = new View[6];
    private final Button[] gBtn = new Button[6];
    private boolean guideOpen = true;
    private boolean guideTouched = false;
    // 开关
    private Switch swWake, swFloat;
    private boolean binding;

    private final Handler h = new Handler();
    private final Runnable refresh = new Runnable() {
        public void run() {
            refreshUi();
            h.postDelayed(this, 400);
        }
    };

    // ---------------------------------------------------------------- 基础工具

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable round(int color, float radiusDp, int strokeColor, int strokeDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0) g.setStroke(dp(strokeDp), strokeColor);
        return g;
    }

    private GradientDrawable grad(int c1, int c2, float radiusDp, GradientDrawable.Orientation o) {
        GradientDrawable g = new GradientDrawable(o, new int[]{c1, c2});
        g.setCornerRadius(dp(radiusDp));
        return g;
    }

    private GradientDrawable grad3(int c1, int c2, int c3, float radiusDp, GradientDrawable.Orientation o) {
        GradientDrawable g = new GradientDrawable(o, new int[]{c1, c2, c3});
        g.setCornerRadius(dp(radiusDp));
        return g;
    }

    private StateListDrawable btnBg(int normal, int pressed) {
        StateListDrawable d = new StateListDrawable();
        d.addState(new int[]{android.R.attr.state_pressed}, round(pressed, 23, 0, 0));
        d.addState(new int[]{}, round(normal, 23, 0, 0));
        return d;
    }

    private StateListDrawable btnBgStroke(int normal, int pressed, int stroke) {
        StateListDrawable d = new StateListDrawable();
        d.addState(new int[]{android.R.attr.state_pressed}, round(pressed, 23, stroke, 1));
        d.addState(new int[]{}, round(normal, 23, stroke, 1));
        return d;
    }

    private StateListDrawable gradState(int c1, int c2, int pressed, float radiusDp) {
        StateListDrawable d = new StateListDrawable();
        GradientDrawable p = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{pressed, pressed});
        p.setCornerRadius(dp(radiusDp));
        d.addState(new int[]{android.R.attr.state_pressed}, p);
        GradientDrawable n = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{c1, c2});
        n.setCornerRadius(dp(radiusDp));
        d.addState(new int[]{}, n);
        return d;
    }

    private TextView text(CharSequence s, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(TF_MED);
        t.setLineSpacing(dp(2), 1f);
        return t;
    }

    /** 版本号取自 APK 清单（避免与 AndroidManifest 漂移），失败时回退常量。 */
    private String verName() {
        try {
            String v = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            if (v != null && v.length() > 0) return "v" + v;
        } catch (Throwable ignored) {
        }
        return VER;
    }

    private LinearLayout card() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setPadding(dp(16), dp(14), dp(16), dp(14));
        c.setBackground(round(C_CARD, 18, 0, 0));
        c.setElevation(dp(2));
        return c;
    }

    private LinearLayout.LayoutParams mm(int top) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(top);
        return p;
    }

    private Button button(String label, boolean primary, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTypeface(TF_MED);
        b.setTextColor(primary ? 0xFFFFFFFF : C_TEXT);
        if (primary) {
            b.setBackground(gradState(0xFF0F766E, 0xFF14A38F, 0xFF0B5B55, 23));
            b.setElevation(dp(2));
        } else {
            b.setBackground(btnBgStroke(C_CARD, 0xFFEEF3F8, C_LINE));
            b.setElevation(0);
        }
        b.setStateListAnimator(null);
        b.setPadding(dp(8), 0, dp(8), 0);
        b.setMinHeight(dp(46));
        b.setMinimumHeight(dp(46));
        b.setGravity(Gravity.CENTER);
        b.setOnClickListener(l);
        return b;
    }

    private Button miniButton(String label, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        b.setTypeface(TF_MED);
        b.setTextColor(C_PRIMARY);
        b.setBackground(btnBg(C_PRIMARY_L, 0xFFCDE9E4));
        b.setStateListAnimator(null);
        b.setPadding(dp(4), 0, dp(4), 0);
        b.setMinHeight(dp(34));
        b.setMinimumHeight(dp(34));
        b.setGravity(Gravity.CENTER);
        b.setOnClickListener(l);
        return b;
    }

    /** 小节标题：左侧短竖条 + 标题文字。 */
    private LinearLayout sectionTitle(String s) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        View bar = new View(this);
        bar.setBackground(round(C_PRIMARY, 2, 0, 0));
        row.addView(bar, new LinearLayout.LayoutParams(dp(4), dp(15)));
        TextView t = text(s, 14.5f, C_TEXT, true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = dp(8);
        row.addView(t, lp);
        return row;
    }

    private void addSection(LinearLayout parent, String s) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(9);
        parent.addView(sectionTitle(s), lp);
    }

    /** 小胶囊文字（分类/提示标签）。 */
    private TextView pill(String s, float sp, int fg, int bg) {
        TextView t = text(s, sp, fg, true);
        t.setBackground(round(bg, 8, 0, 0));
        t.setPadding(dp(8), dp(3), dp(8), dp(3));
        return t;
    }

    /** 圆角方形字符图标（用于开关行）。 */
    private TextView iconTile(String ch) {
        TextView t = text(ch, 14f, C_PRIMARY, true);
        t.setGravity(Gravity.CENTER);
        t.setBackground(round(C_PRIMARY_L, 10, 0, 0));
        return t;
    }

    private LinearLayout tileRow() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        return row;
    }

    /** 向磁贴行添加一枚「标签 + 值」磁贴，返回值 TextView 供刷新。 */
    private TextView addTile(LinearLayout row, String label, float weight, boolean last) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(10), dp(8), dp(10), dp(8));
        box.setBackground(round(C_TILE, 12, 0, 0));
        TextView l = text(label, 10.5f, C_SUB, false);
        l.setSingleLine(true);
        box.addView(l);
        TextView v = text("—", 13f, C_TEXT, true);
        v.setPadding(0, dp(2), 0, 0);
        v.setSingleLine(true);
        v.setEllipsize(TextUtils.TruncateAt.END);
        box.addView(v);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, weight);
        if (!last) lp.rightMargin = dp(8);
        row.addView(box, lp);
        return v;
    }

    private void tintSwitch(Switch sw) {
        int[][] st = {{android.R.attr.state_checked}, {}};
        sw.setThumbTintList(new ColorStateList(st, new int[]{0xFFFFFFFF, 0xFFFFFFFF}));
        sw.setTrackTintList(new ColorStateList(st, new int[]{C_PRIMARY, 0xFFCBD5E1}));
    }

    // ---------------------------------------------------------------- 生命周期

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = new Prefs(this);
        reg = CommandRegistry.get(this);

        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackground(grad(C_BG_TOP, C_BG_BOT, 0, GradientDrawable.Orientation.TOP_BOTTOM));
        page.setPadding(dp(14), dp(12), dp(14), dp(10));

        // ---------------- 顶部 Hero
        page.addView(heroCard());

        // ---------------- 双栏主体
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        bodyLp.topMargin = dp(10);
        page.addView(body, bodyLp);

        // ========== 左栏：引导 + 状态 + 控制 + 按钮
        ScrollView leftScroll = new ScrollView(this);
        leftScroll.setVerticalScrollBarEnabled(false);
        LinearLayout left = new LinearLayout(this);
        left.setOrientation(LinearLayout.VERTICAL);
        left.setPadding(0, 0, dp(5), dp(8));
        leftScroll.addView(left, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(leftScroll, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f));

        left.addView(guideCard(), mm(0));
        left.addView(statusCard(), mm(10));
        left.addView(controlCard(), mm(10));

        // 操作按钮行
        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowLp.topMargin = dp(10);
        left.addView(row1, rowLp);
        row1.addView(button("立即聆听", true, new View.OnClickListener() {
            public void onClick(View v) {
                VoiceService.sendAction(MainActivity.this, VoiceService.ACTION_TAP);
            }
        }), rowWeight(1f, 0, 3));
        row1.addView(button("重载模型", false, new View.OnClickListener() {
            public void onClick(View v) {
                toast("正在重载模型…");
                VoiceService.sendAction(MainActivity.this, VoiceService.ACTION_RELOAD);
            }
        }), rowWeight(1f, 4, 3));
        row1.addView(button("测试提示音", false, new View.OnClickListener() {
            public void onClick(View v) {
                Beep.demo();
                String mv = Beep.mediaVolumeText();
                String hint = mv.isEmpty() ? "" : (mv.startsWith("0/") ? "（媒体音量为 0，提示音会静音，请按音量键调大）" : "（媒体音量 " + mv + "，按机身音量键可调）");
                toast("依次播放：唤醒 / 成功 / 失败 / 关机确认" + hint);
            }
        }), rowWeight(1f, 0, 4));

        // ========== 右栏：指令表 + 日志
        ScrollView rightScroll = new ScrollView(this);
        rightScroll.setVerticalScrollBarEnabled(false);
        LinearLayout right = new LinearLayout(this);
        right.setOrientation(LinearLayout.VERTICAL);
        right.setPadding(dp(5), 0, 0, dp(8));
        rightScroll.addView(right, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(rightScroll, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f));

        right.addView(commandCard(), mm(0));
        right.addView(logCard(), mm(10));

        setContentView(page);

        bindListeners();

        if (Root.state == Root.UNKNOWN) probeRoot(false);
        ensureWhitelisted();
    }

    private LinearLayout.LayoutParams rowWeight(float w, int left, int right) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, w);
        p.leftMargin = dp(left);
        p.rightMargin = dp(right);
        return p;
    }

    // ---------------------------------------------------------------- Hero

    private LinearLayout heroCard() {
        LinearLayout hero = new LinearLayout(this);
        hero.setOrientation(LinearLayout.HORIZONTAL);
        hero.setGravity(Gravity.CENTER_VERTICAL);
        hero.setPadding(dp(18), dp(14), dp(16), dp(14));
        hero.setBackground(grad3(0xFF0B4F4A, 0xFF0F766E, 0xFF14A38F, 20, GradientDrawable.Orientation.TL_BR));
        hero.setElevation(dp(4));

        // 左：图标 + 标题 + 副标题 + 作者
        LinearLayout hLeft = new LinearLayout(this);
        hLeft.setOrientation(LinearLayout.VERTICAL);
        hero.addView(hLeft, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        LinearLayout trow = new LinearLayout(this);
        trow.setOrientation(LinearLayout.HORIZONTAL);
        trow.setGravity(Gravity.CENTER_VERTICAL);
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.mipmap.ic_launcher);
        trow.addView(icon, new LinearLayout.LayoutParams(dp(32), dp(32)));
        TextView title = text("龙猫语音助手", 21f, 0xFFFFFFFF, true);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tlp.leftMargin = dp(10);
        trow.addView(title, tlp);
        TextView ver = text(verName(), 11f, 0xFFFFFFFF, true);
        ver.setBackground(round(0x33FFFFFF, 10, 0, 0));
        ver.setPadding(dp(8), dp(2), dp(8), dp(2));
        LinearLayout.LayoutParams vlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        vlp.leftMargin = dp(8);
        trow.addView(ver, vlp);
        hLeft.addView(trow);

        TextView sub = text("离线语音控制 · 唤醒词「" + reg.wakeSay + "」· 听到「叮」后 "
                + (VoiceService.LISTEN_WINDOW_MS / 1000) + " 秒内说指令（说话时自动延长，最长 "
                + (VoiceService.LISTEN_MAX_MS / 1000) + " 秒）", 11.5f, 0xD9FFFFFF, false);
        sub.setPadding(0, dp(7), 0, 0);
        sub.setSingleLine(true);
        sub.setEllipsize(TextUtils.TruncateAt.END);
        hLeft.addView(sub);

        TextView author = text("作者：" + AUTHOR, 11.5f, 0x99FFFFFF, false);
        author.setPadding(0, dp(3), 0, 0);
        hLeft.addView(author);

        // 右：状态胶囊 + 电平条
        LinearLayout hRight = new LinearLayout(this);
        hRight.setOrientation(LinearLayout.VERTICAL);
        hRight.setGravity(Gravity.END);
        hero.addView(hRight);

        LinearLayout chip = new LinearLayout(this);
        chip.setOrientation(LinearLayout.HORIZONTAL);
        chip.setGravity(Gravity.CENTER_VERTICAL);
        chip.setPadding(dp(10), dp(6), dp(12), dp(6));
        chip.setBackground(round(0x26FFFFFF, 14, 0x47FFFFFF, 1));
        vStateDot = new View(this);
        chip.addView(vStateDot, new LinearLayout.LayoutParams(dp(8), dp(8)));
        tvStateChip = text("待命", 13.5f, 0xFFFFFFFF, true);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        clp.leftMargin = dp(7);
        chip.addView(tvStateChip, clp);
        hRight.addView(chip);

        pbLevel = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        pbLevel.setMax(100);
        pbLevel.setProgressTintList(ColorStateList.valueOf(0xE6FFFFFF));
        pbLevel.setProgressBackgroundTintList(ColorStateList.valueOf(0x33FFFFFF));
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(dp(150), dp(5));
        plp.topMargin = dp(11);
        hRight.addView(pbLevel, plp);

        tvHeroLevel = text("电平 -- dB", 11f, 0xB3FFFFFF, false);
        tvHeroLevel.setPadding(0, dp(4), 0, 0);
        hRight.addView(tvHeroLevel);
        return hero;
    }

    // ---------------------------------------------------------------- 安装引导

    private LinearLayout guideCard() {
        LinearLayout c = card();
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        View bar = new View(this);
        bar.setBackground(round(C_PRIMARY, 2, 0, 0));
        head.addView(bar, new LinearLayout.LayoutParams(dp(4), dp(15)));
        tvGuideTitle = text("安装引导", 14.5f, C_TEXT, true);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        tlp.leftMargin = dp(8);
        head.addView(tvGuideTitle, tlp);
        tvGuideHint = text("收起 ▲", 11.5f, C_PRIMARY, true);
        head.addView(tvGuideHint);
        head.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                guideTouched = true;
                guideOpen = !guideOpen;
                applyGuideOpen();
            }
        });
        c.addView(head);

        guideBody = new LinearLayout(this);
        guideBody.setOrientation(LinearLayout.VERTICAL);
        c.addView(guideBody);

        TextView tip = text("按顺序完成基础授权即可使用；最后两项为「完整能力」（可选，无 root 时息屏用设备管理器、Root 用于关机与按键兜底）。",
                11.5f, C_SUB, false);
        tip.setPadding(0, dp(7), 0, dp(2));
        guideBody.addView(tip);

        for (int i = 0; i < 6; i++) {
            final int idx = i;
            if (i == 4) {
                TextView sep = text("完整能力（可选）", 11.5f, C_SUB, true);
                sep.setPadding(0, dp(8), 0, dp(2));
                guideBody.addView(sep);
            }
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(0, dp(3), 0, dp(3));
            View dot = new View(this);
            row.addView(dot, new LinearLayout.LayoutParams(dp(8), dp(8)));
            gDot[i] = dot;
            TextView t = text("", 12.5f, C_TEXT, false);
            LinearLayout.LayoutParams tlp2 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            tlp2.leftMargin = dp(9);
            row.addView(t, tlp2);
            Button b = miniButton("", new View.OnClickListener() {
                public void onClick(View v) {
                    onGuideClick(idx);
                }
            });
            LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(dp(66), dp(34));
            blp.leftMargin = dp(8);
            row.addView(b, blp);
            guideBody.addView(row);
            gItem[i] = t;
            gBtn[i] = b;
        }
        TextView tok = text("广播令牌（非语音入口）：" + prefs.token()
                + "\nam broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver --es token <令牌> --es id play_pause",
                11f, C_SUB, false);
        tok.setPadding(dp(10), dp(8), dp(10), dp(8));
        tok.setBackground(round(C_TILE, 10, 0, 0));
        tok.setTextIsSelectable(true);
        LinearLayout.LayoutParams tlpm = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tlpm.topMargin = dp(8);
        guideBody.addView(tok, tlpm);
        return c;
    }

    private void applyGuideOpen() {
        if (guideBody != null) guideBody.setVisibility(guideOpen ? View.VISIBLE : View.GONE);
        if (tvGuideHint != null) tvGuideHint.setText(guideOpen ? "收起 ▲" : "展开 ▼");
    }

    private void onGuideClick(int idx) {
        if (idx == 0) {
            if (Caps.record(this)) {
                toast("录音权限已授权");
            } else {
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
            }
        } else if (idx == 1) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } catch (Throwable t) {
                toast("打开悬浮窗设置失败: " + t);
            }
        } else if (idx == 2) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                        Uri.parse("package:" + getPackageName())));
            } catch (Throwable t) {
                toast("打开修改系统设置失败: " + t);
            }
        } else if (idx == 3) {
            if (batteryOk()) {
                toast("已在系统电量白名单中");
                return;
            }
            Root.exec("dumpsys deviceidle whitelist +" + getPackageName(), null);
            h.postDelayed(new Runnable() {
                public void run() {
                    if (batteryOk()) {
                        toast("已加入系统电量白名单");
                    } else {
                        try {
                            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                    Uri.parse("package:" + getPackageName())));
                        } catch (Throwable t) {
                            try {
                                startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
                            } catch (Throwable t2) {
                                toast("打开电池优化设置失败: " + t2);
                            }
                        }
                    }
                }
            }, 1600);
        } else if (idx == 4) {
            if (LockAdmin.active(this)) {
                toast("设备管理器已激活（息屏可用）");
            } else {
                LockAdmin.requestActivate(this);
            }
        } else if (idx == 5) {
            if (Root.granted()) {
                toast("Root 已授权");
            } else {
                probeRoot(true);
            }
        }
    }

    /** 申请 / 检测 Root。byUser=true 时给明确提示（首次会弹系统授权框）。 */
    private void probeRoot(final boolean byUser) {
        if (byUser) toast("正在申请 Root 权限，请在设备上允许…");
        Root.probe(new Root.Cb() {
            public void done(final boolean ok, String out) {
                h.post(new Runnable() {
                    public void run() {
                        if (byUser) {
                            toast(ok ? "Root 已授权：完整能力可用（关机 / 息屏）"
                                    : "未获得 Root 权限：使用基础能力（息屏可用设备管理器）");
                        }
                    }
                });
            }
        });
    }

    private void refreshGuide() {
        boolean rec = Caps.record(this);
        boolean ov = Caps.overlay(this);
        boolean wr = Caps.writeSettings(this);
        boolean bat = Caps.batteryOk(this);
        boolean adm = Caps.adminActive(this);
        boolean root = Root.granted();
        setGuideItem(0, rec, "已授权", "未授权", true);
        setGuideItem(1, ov, "已允许", "未允许", false);
        setGuideItem(2, wr, "已授权", "未授权", true);
        setGuideItem(3, bat, "已加入", "未加入", true);
        setGuideItem(4, adm, "已激活", "未激活", false);
        setGuideItem(5, root, "已授权", Root.state == Root.DENIED ? "不可用" : "未检测", false);
        int base = (rec ? 1 : 0) + (ov ? 1 : 0) + (wr ? 1 : 0) + (bat ? 1 : 0);
        int full = (adm ? 1 : 0) + (root ? 1 : 0);
        tvGuideTitle.setText("安装引导 · 基础 " + base + "/4 · 完整 " + full + "/2");
        if (!guideTouched) {
            // 基础与完整能力全部就绪后自动收起，只留一行标题（点标题可再展开）
            boolean collapse = base == 4 && full == 2;
            if (collapse == guideOpen) {
                guideOpen = !collapse;
                applyGuideOpen();
            }
        }
    }

    private void setGuideItem(int i, boolean ok, String okTxt, String badTxt, boolean required) {
        gItem[i].setText(G_NAME[i] + " " + G_DESC[i] + " · " + (ok ? okTxt : badTxt));
        gItem[i].setTextColor(ok ? C_TEXT : (required ? C_ERR : C_WARN));
        gDot[i].setBackground(round(ok ? C_OK : (required ? C_ERR : C_WARN), 99, 0, 0));
        Button b = gBtn[i];
        b.setText(ok ? "已完成" : G_ACT[i]);
        b.setEnabled(!ok);
        b.setAlpha(ok ? 0.45f : 1f);
    }

    private boolean batteryOk() {
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    /** 有 root 时静默加入系统电量白名单，避免后台被 app idle 停服务。 */
    private void ensureWhitelisted() {
        if (batteryOk()) return;
        Root.exec("dumpsys deviceidle whitelist +" + getPackageName(), null);
    }

    // ---------------------------------------------------------------- 状态卡片

    private LinearLayout statusCard() {
        LinearLayout c = card();
        addSection(c, "运行状态");

        LinearLayout r1 = tileRow();
        c.addView(r1, mm(0));
        tvValService = addTile(r1, "服务", 1f, false);
        tvValModel = addTile(r1, "模型", 1f, false);
        tvValAudio = addTile(r1, "音频", 1f, false);
        tvValMic = addTile(r1, "麦克风", 1f, true);

        LinearLayout r2 = tileRow();
        c.addView(r2, mm(8));
        tvValState = addTile(r2, "状态", 1f, false);
        tvValLevel = addTile(r2, "电平", 1f, false);
        tvValRoot = addTile(r2, "Root", 1f, false);
        tvValPerm = addTile(r2, "权限", 1f, true);

        // 最近命中横幅
        LinearLayout hit = new LinearLayout(this);
        hit.setOrientation(LinearLayout.HORIZONTAL);
        hit.setGravity(Gravity.CENTER_VERTICAL);
        hit.setPadding(dp(12), dp(9), dp(12), dp(9));
        hit.setBackground(round(C_PRIMARY_L, 12, 0, 0));
        TextView hl = text("最近命中", 11.5f, C_PRIMARY, true);
        hit.addView(hl);
        tvLastHit = text("暂无", 13f, C_TEXT, true);
        tvLastHit.setSingleLine(true);
        tvLastHit.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        hlp.leftMargin = dp(10);
        hit.addView(tvLastHit, hlp);
        LinearLayout.LayoutParams hitLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hitLp.topMargin = dp(8);
        c.addView(hit, hitLp);

        tvErr = text("", 12f, C_ERR, false);
        tvErr.setBackground(round(0xFFFEF2F2, 10, 0xFFFECACA, 1));
        tvErr.setPadding(dp(10), dp(8), dp(10), dp(8));
        tvErr.setVisibility(View.GONE);
        LinearLayout.LayoutParams elp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        elp.topMargin = dp(8);
        c.addView(tvErr, elp);
        return c;
    }

    // ---------------------------------------------------------------- 控制卡片

    private LinearLayout controlCard() {
        LinearLayout c = card();
        addSection(c, "语音控制");

        // 常驻唤醒
        LinearLayout wakeRow = new LinearLayout(this);
        wakeRow.setOrientation(LinearLayout.HORIZONTAL);
        wakeRow.setGravity(Gravity.CENTER_VERTICAL);
        wakeRow.addView(iconTile("唤"), new LinearLayout.LayoutParams(dp(32), dp(32)));
        LinearLayout wakeTexts = new LinearLayout(this);
        wakeTexts.setOrientation(LinearLayout.VERTICAL);
        wakeTexts.setPadding(dp(10), 0, dp(8), 0);
        wakeTexts.addView(text("常驻唤醒", 14.5f, C_TEXT, true));
        wakeTexts.addView(text("说「" + reg.wakeSay + "」唤醒，息屏后仍生效", 11.5f, C_SUB, false));
        wakeRow.addView(wakeTexts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        swWake = new Switch(this);
        swWake.setShowText(false);
        tintSwitch(swWake);
        wakeRow.addView(swWake);
        c.addView(wakeRow);

        View div1 = new View(this);
        div1.setBackgroundColor(C_LINE);
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1));
        dlp.topMargin = dp(10);
        dlp.bottomMargin = dp(10);
        c.addView(div1, dlp);

        // 悬浮麦克风
        LinearLayout floatRow = new LinearLayout(this);
        floatRow.setOrientation(LinearLayout.HORIZONTAL);
        floatRow.setGravity(Gravity.CENTER_VERTICAL);
        floatRow.addView(iconTile("浮"), new LinearLayout.LayoutParams(dp(32), dp(32)));
        LinearLayout floatTexts = new LinearLayout(this);
        floatTexts.setOrientation(LinearLayout.VERTICAL);
        floatTexts.setPadding(dp(10), 0, dp(8), 0);
        floatTexts.addView(text("悬浮麦克风", 14.5f, C_TEXT, true));
        floatTexts.addView(text("点一下直接聆听，长按打开本页，可拖动并记忆位置", 11.5f, C_SUB, false));
        floatRow.addView(floatTexts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        swFloat = new Switch(this);
        swFloat.setShowText(false);
        tintSwitch(swFloat);
        floatRow.addView(swFloat);
        c.addView(floatRow);

        // 识别灵敏度说明（浅色信息块）
        LinearLayout info = new LinearLayout(this);
        info.setOrientation(LinearLayout.VERTICAL);
        info.setPadding(dp(12), dp(10), dp(12), dp(10));
        info.setBackground(round(C_TILE, 12, 0, 0));
        info.addView(text("识别灵敏度（已按词调优，无需手调）", 12.5f, C_TEXT, true));
        info.addView(text("唤醒「" + reg.wakeSay + "」：加成 4.0 · 阈值 0.03 · 束宽 10（优先保唤醒）", 11f, C_SUB, false));
        info.addView(text("命令词：加成 1.6 · 阈值 0.14", 11f, C_SUB, false));
        info.addView(text("共 " + reg.sayCount() + " 种说法 / " + reg.commands.size()
                + " 条命令，由 assets/commands.json 注册表驱动（加词只需改 JSON → 生成词表 → 构建）", 11f, C_SUB, false));
        LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ilp.topMargin = dp(12);
        c.addView(info, ilp);
        return c;
    }

    // ---------------------------------------------------------------- 指令表 / 日志

    private LinearLayout commandCard() {
        LinearLayout c = card();
        addSection(c, "指令表 · 唤醒后 " + (VoiceService.LISTEN_WINDOW_MS / 1000) + " 秒内有效");

        // 唤醒说明块
        LinearLayout wake = new LinearLayout(this);
        wake.setOrientation(LinearLayout.VERTICAL);
        wake.setPadding(dp(12), dp(9), dp(12), dp(9));
        wake.setBackground(round(C_PRIMARY_L, 12, 0, 0));
        LinearLayout wr = new LinearLayout(this);
        wr.setOrientation(LinearLayout.HORIZONTAL);
        wr.setGravity(Gravity.CENTER_VERTICAL);
        wr.addView(text(reg.wakeSay, 14f, C_PRIMARY, true));
        TextView wd = text("  → 自动亮屏 + 提示音，开始聆听", 12f, C_TEXT, false);
        wr.addView(wd);
        wake.addView(wr);
        wake.addView(text("共 " + reg.sayCount() + " 种说法（含唤醒词）", 11f, C_SUB, false));
        LinearLayout.LayoutParams wlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        wlp.bottomMargin = dp(4);
        c.addView(wake, wlp);

        String[] cats = {"系统", "媒体", "显示", "应用"};
        int[] catColor = {0xFF0F766E, 0xFFD97706, 0xFF2563EB, 0xFF7C3AED};
        for (int ci = 0; ci < cats.length; ci++) {
            // 分类标题
            LinearLayout ch = new LinearLayout(this);
            ch.setOrientation(LinearLayout.HORIZONTAL);
            ch.setGravity(Gravity.CENTER_VERTICAL);
            View dot = new View(this);
            dot.setBackground(round(catColor[ci], 99, 0, 0));
            ch.addView(dot, new LinearLayout.LayoutParams(dp(6), dp(6)));
            TextView cn = text(cats[ci], 11.5f, C_SUB, true);
            cn.setLetterSpacing(0.08f);
            LinearLayout.LayoutParams cnlp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            cnlp.leftMargin = dp(6);
            ch.addView(cn, cnlp);
            LinearLayout.LayoutParams chlp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            chlp.topMargin = dp(10);
            chlp.bottomMargin = dp(4);
            c.addView(ch, chlp);

            for (int k = 0; k < reg.commands.size(); k++) {
                CommandRegistry.Command cmd = reg.commands.get(k);
                if (!cats[ci].equals(cmd.cat)) continue;
                LinearLayout row = new LinearLayout(this);
                row.setOrientation(LinearLayout.HORIZONTAL);
                row.setGravity(Gravity.CENTER_VERTICAL);
                row.setPadding(0, dp(2), 0, dp(2));
                TextView tag = text(cmd.label, 11.5f, C_PRIMARY, true);
                tag.setBackground(round(C_PRIMARY_L, 8, 0, 0));
                tag.setPadding(dp(9), dp(3), dp(9), dp(3));
                tag.setMinWidth(dp(62));
                tag.setGravity(Gravity.CENTER);
                tag.setSingleLine(true);
                row.addView(tag);
                StringBuilder sb = new StringBuilder();
                for (int j = 0; j < cmd.say.size(); j++) {
                    if (j > 0) sb.append(" / ");
                    sb.append(cmd.say.get(j));
                }
                TextView says = text(sb.toString(), 12.5f, C_TEXT, false);
                LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                slp.leftMargin = dp(9);
                row.addView(says, slp);
                c.addView(row);
            }
        }

        TextView beepTip = text("提示音跟随媒体音量（机身音量键调节）：唤醒「柔和上行 ×3 随机」· 成功「完整上行」· 失败/超时「柔和下行双音」· 关机确认「上扬询问」· 已收到「极轻点按」· 未开口「下行轻音」\n"
                + "唤醒后悬浮球蓝环倒计时，检测到人声时内圈白环脉冲；命令执行中白环一闪，完成后绿环（成功）/ 红环（失败）；聆听 4 s 没开口琥珀环轻提示；支持「" + reg.wakeSay + " + 命令」一口气连说",
                11f, C_SUB, false);
        beepTip.setPadding(0, dp(10), 0, 0);
        c.addView(beepTip);
        return c;
    }

    private LinearLayout logCard() {
        LinearLayout c = card();
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.addView(sectionTitle("识别日志"), new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        head.addView(pill("最近 60 条", 11f, C_SUB, C_TILE));
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hlp.bottomMargin = dp(9);
        c.addView(head, hlp);

        tvLogs = text("", 10.5f, 0xFFB8E8DC, false);
        tvLogs.setTypeface(TF_MONO);
        tvLogs.setLineSpacing(dp(2), 1f);
        tvLogs.setTextIsSelectable(true);
        tvLogs.setBackground(round(0xFF0F172A, 14, 0, 0));
        tvLogs.setPadding(dp(12), dp(10), dp(12), dp(10));
        c.addView(tvLogs, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return c;
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    private void bindListeners() {
        swWake.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton b, boolean checked) {
                if (binding) return;
                prefs.setWakeEnabled(checked);
                VoiceService.sendAction(MainActivity.this, VoiceService.ACTION_PREFS);
            }
        });
        swFloat.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton b, boolean checked) {
                if (binding) return;
                prefs.setFloatEnabled(checked);
                VoiceService.sendAction(MainActivity.this, VoiceService.ACTION_PREFS);
            }
        });
    }

    private void bindValues() {
        binding = true;
        swWake.setChecked(prefs.wakeEnabled());
        swFloat.setChecked(prefs.floatEnabled());
        binding = false;
    }

    private boolean granted(String perm) {
        return checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent();
    }

    /** 支持 `am start --ez probe true` 触发采集探测；`--ez rec 8 --ei cfg N` 触发设备端录音。 */
    private void handleIntent() {
        Intent it = getIntent();
        if (it == null) return;
        if (it.getBooleanExtra("probe", false)) {
            it.removeExtra("probe");
            VoiceService.sendAction(this, VoiceService.ACTION_PROBE);
        }
        if (it.getBooleanExtra("rate", false)) {
            it.removeExtra("rate");
            VoiceService.sendAction(this, VoiceService.ACTION_RATE);
        }
        int recSec = it.getIntExtra("rec", 0);
        if (recSec > 0) {
            int cfg = it.getIntExtra("cfg", 0);
            it.removeExtra("rec");
            Intent i = new Intent(this, VoiceService.class).setAction(VoiceService.ACTION_REC)
                    .putExtra("sec", Math.min(recSec, 45)).putExtra("cfg", cfg);
            if (VoiceService.sRunning) {
                startService(i);
            } else {
                startForegroundService(i);
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        handleIntent();
        bindValues();
        if (Root.state == Root.UNKNOWN) probeRoot(false);
        boolean rec = granted(Manifest.permission.RECORD_AUDIO);
        if (!rec) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        }
        if (!VoiceService.sRunning) {
            VoiceService.sendAction(this, VoiceService.ACTION_RELOAD);
        } else if (rec && !VoiceService.sEngineReady && !VoiceService.sLoading) {
            VoiceService.sendAction(this, VoiceService.ACTION_RELOAD);
        } else {
            // 回到前台时重新套用开关（覆盖刚从系统设置里授予悬浮窗权限的情况）
            VoiceService.sendAction(this, VoiceService.ACTION_PREFS);
        }
        ensureWhitelisted();
        h.removeCallbacks(refresh);
        h.post(refresh);
    }

    @Override
    protected void onPause() {
        super.onPause();
        h.removeCallbacks(refresh);
    }

    private String stateName(int s) {
        if (s == VoiceService.ST_LISTEN) return "聆听中";
        if (s == VoiceService.ST_CONFIRM) return "等待确认关机";
        return "待命";
    }

    private int stateColor(int s) {
        if (s == VoiceService.ST_LISTEN) return C_PRIMARY;
        if (s == VoiceService.ST_CONFIRM) return C_ERR;
        return C_OK;
    }

    private void refreshUi() {
        long now = SystemClock.uptimeMillis();

        // 安装引导卡片（授权状态实时刷新）
        refreshGuide();

        // ---- Hero 状态胶囊 + 电平条
        int st = VoiceService.sState;
        String chip;
        if (st == VoiceService.ST_LISTEN) {
            chip = String.format("聆听中 %.1fs", Math.max(0, VoiceService.sListenUntil - now) / 1000.0);
        } else if (st == VoiceService.ST_CONFIRM) {
            chip = String.format("确认关机 %.1fs", Math.max(0, VoiceService.sConfirmUntil - now) / 1000.0);
        } else {
            chip = "待命";
        }
        tvStateChip.setText(chip);
        int dotColor = st == VoiceService.ST_LISTEN ? 0xFFFFFFFF : (st == VoiceService.ST_CONFIRM ? 0xFFFCA5A5 : 0xFF86EFAC);
        vStateDot.setBackground(round(dotColor, 99, 0, 0));

        float db = VoiceService.sDb;
        int lvl = (int) Math.round((db + 70f) / 55f * 100f);
        if (lvl < 0) lvl = 0;
        if (lvl > 100) lvl = 100;
        pbLevel.setProgress(lvl);
        tvHeroLevel.setText(String.format("电平 %.1f dB", db));

        // ---- 磁贴：服务 / 模型 / 音频 / 麦克风
        boolean running = VoiceService.sRunning;
        tvValService.setText(running ? "运行中" : "未运行");
        tvValService.setTextColor(running ? C_OK : C_ERR);

        String model = VoiceService.sEngineReady ? "已加载" : (VoiceService.sLoading ? "加载中…" : "未加载");
        tvValModel.setText(model);
        tvValModel.setTextColor(VoiceService.sEngineReady ? C_OK : (VoiceService.sLoading ? C_WARN : C_ERR));

        tvValAudio.setText(VoiceService.sAudioOn ? "采集中" : "已停止");
        tvValAudio.setTextColor(VoiceService.sAudioOn ? C_OK : C_WARN);

        String micDiag = VoiceService.sMicDiag;
        boolean micOk = micDiag == null || micDiag.length() == 0;
        tvValMic.setText(micOk ? "正常" : micDiag);
        tvValMic.setTextColor(micOk ? C_OK : C_WARN);

        // ---- 磁贴：状态 / 电平 / Root / 权限
        tvValState.setText(stateName(st));
        tvValState.setTextColor(stateColor(st));
        tvValLevel.setText(String.format("%.1f dB", db));
        tvValLevel.setTextColor(C_TEXT);
        tvValRoot.setText(Caps.rootText());
        tvValRoot.setTextColor(Root.state == Root.GRANTED ? C_OK : (Root.state == Root.DENIED ? C_WARN : C_TEXT));
        boolean rec = granted(Manifest.permission.RECORD_AUDIO);
        boolean overlay = Settings.canDrawOverlays(this);
        boolean write = Settings.System.canWrite(this);
        boolean bat = batteryOk();
        int base = (rec ? 1 : 0) + (overlay ? 1 : 0) + (write ? 1 : 0) + (bat ? 1 : 0);
        tvValPerm.setText(base + "/4");
        tvValPerm.setTextColor(base == 4 ? C_OK : C_WARN);

        // ---- 最近命中（持久化，重启后仍可见）
        String lastId = VoiceService.sLastId;
        long dtMs;
        if (lastId != null && lastId.length() > 0) {
            dtMs = Math.max(0, now - VoiceService.sLastAt);
        } else {
            lastId = prefs.lastHitId();
            dtMs = Math.max(0, System.currentTimeMillis() - prefs.lastHitAt());
        }
        String hit;
        boolean hasHit = lastId != null && lastId.length() > 0;
        if (hasHit) {
            if (dtMs < 60000) hit = lastId + String.format("（%.1f 秒前）", dtMs / 1000.0);
            else if (dtMs < 3600000) hit = lastId + String.format("（%.0f 分钟前）", dtMs / 60000.0);
            else hit = lastId;
        } else {
            hit = "暂无";
        }
        tvLastHit.setText(hit);
        tvLastHit.setTextColor(hasHit ? C_PRIMARY : C_SUB);

        // ---- 错误条
        if (VoiceService.sLastErr != null && VoiceService.sLastErr.length() > 0) {
            tvErr.setVisibility(View.VISIBLE);
            tvErr.setText("最近错误：" + VoiceService.sLastErr);
        } else {
            tvErr.setVisibility(View.GONE);
        }

        StringBuilder lg = new StringBuilder();
        for (String line : Logs.snapshot()) {
            lg.append(line).append('\n');
        }
        tvLogs.setText(lg.toString());
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == 1) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                toast("已获得录音权限");
                VoiceService.sendAction(this, VoiceService.ACTION_RELOAD);
            } else {
                toast("没有录音权限，语音控制不可用");
            }
        }
    }
}
