#!/bin/bash
# 离线构建 com.local.dingvoice（Android 8.1 / API 27，无 Gradle）
set -e
cd "$(dirname "$0")"

# 工具链（Android 8.1 SDK 的 aapt/zipalign/dx + JDK17）默认放工程目录 .tools，可用 DV_TOOLS 覆盖
T=${DV_TOOLS:-$PWD/.tools}
BT=$T/android/android-8.1.0
JAVA=$T/jdk-17.0.13/bin/java.exe
JAVAC=$T/jdk-17.0.13/bin/javac.exe
KEYTOOL=$T/jdk-17.0.13/bin/keytool.exe
AAPT=$BT/aapt.exe
AJ=$BT/android.jar
ZIPALIGN=$BT/zipalign.exe
PY="$PWD/.venv/Scripts/python.exe"

SHERPA_JAR=third_party/maven/aar/classes.jar
KOTLIN_JAR=third_party/maven/libs/kotlin-stdlib-1.7.22.jar
KOTLIN_JDK8_JAR=third_party/maven/libs/kotlin-stdlib-jdk8-1.7.22.jar

# 清理旧产物（用 Python 清理，跨平台更稳妥）
"$PWD/.venv/Scripts/python.exe" - <<'PY'
import os, shutil
for p in ("out/obj", "out/gen", "out/dex", "classes.dex", "unsigned.apk", "aligned.apk", "app.apk"):
    if os.path.isdir(p):
        shutil.rmtree(p, ignore_errors=True)
    elif os.path.exists(p):
        try:
            os.remove(p)
        except OSError:
            pass
PY
mkdir -p out/obj out/dex out/strip out/gen/com/local/dingvoice

cp -f assets/keywords.txt assets/model/keywords.txt

echo "== strip module-info from jars =="
"$PY" - "$SHERPA_JAR" out/strip/sherpa.jar "$KOTLIN_JAR" out/strip/kotlin.jar "$KOTLIN_JDK8_JAR" out/strip/kotlin-jdk8.jar <<'PY'
import sys, zipfile
args = sys.argv[1:]
for i in range(0, len(args), 2):
    src, dst = args[i], args[i + 1]
    zin = zipfile.ZipFile(src)
    zout = zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        n = item.filename
        if n.startswith('META-INF/') and (n.endswith('.SF') or n.endswith('.RSA') or n.endswith('.DSA') or n == 'META-INF/MANIFEST.MF'):
            continue
        if n.endswith('module-info.class') or n.startswith('META-INF/versions/'):
            continue
        zout.writestr(item, zin.read(n))
    zout.close()
    print('stripped', src, '->', dst)
PY

echo "== R.java =="
"$AAPT" package -f -m -J out/gen -M AndroidManifest.xml -S res -I "$AJ"

echo "== javac =="
find src out/gen -name '*.java' > out/sources.txt
"$JAVAC" -encoding UTF-8 -source 8 -target 8 -nowarn -bootclasspath "$AJ" \
  -classpath "out/strip/sherpa.jar;out/strip/kotlin.jar;out/strip/kotlin-jdk8.jar" \
  -d out/obj @out/sources.txt

echo "== dx =="
"$JAVA" -Xmx1536m -cp "$BT/lib/dx.jar" com.android.dx.command.Main \
  --dex --min-sdk-version=26 --output=classes.dex out/obj out/strip/sherpa.jar out/strip/kotlin.jar out/strip/kotlin-jdk8.jar

echo "== package =="
"$AAPT" package -f -M AndroidManifest.xml -S res -A assets -0 onnx -I "$AJ" -F unsigned.apk
"$AAPT" add unsigned.apk classes.dex

echo "== add native libs (stored) =="
"$PY" - unsigned.apk <<'PY'
import sys, zipfile, os
apk = sys.argv[1]
# 叮当实测 ro.product.cpu.abilist = armeabi-v7a,armeabi，只打 v7a 两份 so（省体积）。
# 如需 arm64：把下面 v7a 两行换成 libs/arm64-v8a/libsherpa-onnx-jni.so 与
# third_party/maven/ort/jni/arm64-v8a/libonnxruntime.so 即可。
add = [('libs/armeabi-v7a/libsherpa-onnx-jni.so', 'lib/armeabi-v7a/libsherpa-onnx-jni.so'),
       ('third_party/maven/ort/jni/armeabi-v7a/libonnxruntime.so', 'lib/armeabi-v7a/libonnxruntime.so')]
with zipfile.ZipFile(apk, 'a', zipfile.ZIP_STORED) as z:
    names = set(z.namelist())
    for src, dst in add:
        if dst in names:
            continue
        zi = zipfile.ZipInfo(dst, date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_STORED
        zi.external_attr = 0o644 << 16
        with open(src, 'rb') as f:
            z.writestr(zi, f.read())
        print('added', dst, os.path.getsize(src))
PY

"$ZIPALIGN" -f -p 4 unsigned.apk aligned.apk

echo "== sign =="
if [ ! -f dv.jks ]; then
  "$KEYTOOL" -genkeypair -keystore dv.jks -storepass dingvoice -keypass dingvoice \
    -alias dv -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=dingvoice" >/dev/null 2>&1
fi
"$JAVA" -jar "$BT/lib/apksigner.jar" sign \
  --ks dv.jks --ks-pass pass:dingvoice --key-pass pass:dingvoice \
  --ks-key-alias dv --out app.apk aligned.apk

"$JAVA" -jar "$BT/lib/apksigner.jar" verify --print-certs app.apk | head -3
ls -l app.apk
