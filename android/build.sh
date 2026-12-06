#!/usr/bin/env bash
# Builds MovieGuideRemote.apk with the plain Android SDK tools (no Gradle). Run by the GitHub release workflow.
#   ./build.sh 1.0.16
# Signing key: ANDROID_KEYSTORE_B64 + ANDROID_KS_PASS (GitHub secrets). Without them a throwaway key is used,
# which works but means phones have to uninstall the old app before installing the next one.
set -euo pipefail
cd "$(dirname "$0")"
VER="${1:-0.0.0}"
REV="${2:-0}"                       # when the android/ folder last changed (git commit time) - see release workflow
IFS=. read -r A B C _ <<< "${VER}.0.0.0"
CODE=$(( ${A:-0} * 10000 + ${B:-0} * 100 + ${C:-0} ))
[ "$CODE" -gt 0 ] || CODE=1
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
PLAT=$(ls -d "$SDK"/platforms/android-*/ | grep -E '/android-[0-9]+/$' | sort -V | tail -1)android.jar
BT=$(ls -d "$SDK"/build-tools/*/ | grep -E '/[0-9.]+/$' | sort -V | tail -1)
echo "version $VER (code $CODE, shell rev $REV) - build tools $BT - platform $PLAT"
rm -rf build && mkdir -p build/gen build/classes build/dex
echo "$REV" > assets/shell_rev.txt   # the remote page compares this with the PC's copy to offer updates
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -o build/base.apk -I "$PLAT" --manifest AndroidManifest.xml -A assets --java build/gen \
  --min-sdk-version 21 --target-sdk-version 34 --version-code "$CODE" --version-name "$VER" build/res.zip
javac -source 8 -target 8 -bootclasspath "$PLAT" -classpath "$PLAT" -Xlint:-options -encoding UTF-8 -d build/classes \
  $(find src build/gen -name '*.java')
"$BT/d8" --release --min-api 21 --lib "$PLAT" --output build/dex $(find build/classes -name '*.class')
(cd build/dex && zip -q -X ../base.apk classes.dex)
"$BT/zipalign" -p -f 4 build/base.apk build/aligned.apk
if [ -n "${ANDROID_KEYSTORE_B64:-}" ]; then
  echo "$ANDROID_KEYSTORE_B64" | base64 -d > build/key.jks
  export KSPASS="$ANDROID_KS_PASS"
else
  echo "::warning::No signing key secret - using a throwaway key"
  export KSPASS=throwaway
  keytool -genkeypair -keystore build/key.jks -storepass "$KSPASS" -keypass "$KSPASS" -alias mgremote \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Movie Guide Remote" >/dev/null 2>&1
fi
"$BT/apksigner" sign --ks build/key.jks --ks-pass env:KSPASS --key-pass env:KSPASS --ks-key-alias mgremote \
  --out build/MovieGuideRemote.apk build/aligned.apk
"$BT/apksigner" verify --print-certs build/MovieGuideRemote.apk
echo "$REV" > build/remote_rev.txt     # published next to the APK: the app checks it on GitHub to update without a PC
ls -la build/MovieGuideRemote.apk
