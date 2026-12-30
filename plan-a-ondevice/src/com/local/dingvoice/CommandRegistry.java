package com.local.dingvoice;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * commands.json 注册表（v2.3 基础能力框架的核心数据）。
 *
 * 一条命令 = id + 中文说法(say) + 动作序列(actions, DSL) + 能力(cap) + 风险(risk) + 分组(cat)。
 * - 词表生成脚本 m1_gen_keywords.py 读同一份 JSON，保证「说法」与「动作」永远一致；
 * - 执行器 CommandExecutor 按 actions 逐条解释执行，新增命令不用改 Java；
 * - cap / risk 是元数据：界面用于展示所需能力，广播入口据此拦截 confirm / dangerous。
 */
public final class CommandRegistry {

    public static final class Command {
        public final String id;
        public final String label;
        public final String cat;
        public final String cap;
        public final String risk;
        public final String note;
        public final List<String> say;
        public final List<String> actions;

        Command(String id, String label, String cat, String cap, String risk, String note,
                List<String> say, List<String> actions) {
            this.id = id;
            this.label = label;
            this.cat = cat;
            this.cap = cap;
            this.risk = risk;
            this.note = note;
            this.say = say;
            this.actions = actions;
        }
    }

    public static final class AppRef {
        public final String pkg;
        public final String name;

        AppRef(String pkg, String name) {
            this.pkg = pkg;
            this.name = name;
        }
    }

    private static CommandRegistry instance;

    public final List<Command> commands = new ArrayList<Command>();
    public final Map<String, Command> byId = new LinkedHashMap<String, Command>();
    public final Map<String, AppRef> apps = new LinkedHashMap<String, AppRef>();
    public String wakeId = "wake";
    public String wakeSay = "龙猫龙猫";
    public String error = "";

    public static synchronized CommandRegistry get(Context c) {
        if (instance == null) instance = load(c.getApplicationContext());
        return instance;
    }

    public Command find(String id) {
        return byId.get(id);
    }

    /** 全部中文说法数（含唤醒词），用于界面展示。 */
    public int sayCount() {
        int n = 1;
        for (Command c : commands) n += c.say.size();
        return n;
    }

    private static String readAsset(Context c, String name) throws Exception {
        InputStream in = c.getAssets().open(name);
        try {
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = in.read(b)) > 0) bo.write(b, 0, n);
            return new String(bo.toByteArray(), "UTF-8");
        } finally {
            try {
                in.close();
            } catch (Throwable ignored) {
            }
        }
    }

    private static CommandRegistry load(Context c) {
        CommandRegistry r = new CommandRegistry();
        try {
            JSONObject j = new JSONObject(readAsset(c, "commands.json"));
            JSONObject w = j.optJSONObject("wake");
            if (w != null) {
                r.wakeId = w.optString("id", "wake");
                JSONArray sa = w.optJSONArray("say");
                if (sa != null && sa.length() > 0) r.wakeSay = sa.optString(0, "龙猫龙猫");
            }
            JSONObject a = j.optJSONObject("apps");
            if (a != null) {
                Iterator<String> it = a.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    JSONObject o = a.optJSONObject(k);
                    if (o != null) r.apps.put(k, new AppRef(o.optString("pkg", ""), o.optString("name", "")));
                }
            }
            JSONArray arr = j.optJSONArray("commands");
            if (arr != null) {
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o == null) continue;
                    List<String> say = new ArrayList<String>();
                    JSONArray sa = o.optJSONArray("say");
                    if (sa != null) for (int k = 0; k < sa.length(); k++) say.add(sa.optString(k));
                    List<String> act = new ArrayList<String>();
                    JSONArray ac = o.optJSONArray("actions");
                    if (ac != null) for (int k = 0; k < ac.length(); k++) act.add(ac.optString(k));
                    String id = o.optString("id", "");
                    if (id.length() == 0) continue;
                    Command cmd = new Command(id, o.optString("label", id), o.optString("cat", "其他"),
                            o.optString("cap", "base"), o.optString("risk", "safe"), o.optString("note", ""),
                            say, act);
                    r.commands.add(cmd);
                    r.byId.put(id, cmd);
                }
            }
            Logs.add("CMD", "registry: " + r.commands.size() + " cmds / " + r.sayCount() + " phrases");
        } catch (Throwable t) {
            r.error = String.valueOf(t);
            Logs.add("CMD", "registry load fail: " + t);
        }
        return r;
    }
}
