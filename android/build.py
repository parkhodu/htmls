"""Build and verify the signed APK using JDK 21 and Android SDK 36 on Windows."""
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

root = Path(__file__).resolve().parent
sdk = Path(os.environ.get("ANDROID_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk")
tools = sdk / "build-tools/36.0.0"
platform = sdk / "platforms/android-36/android.jar"
key = Path.home() / ".android/devarchive/release.p12"


def run(*args):
    subprocess.run(args, cwd=root, check=True)


if not key.is_file() or not os.getenv("DEVARCHIVE_STORE_PASS"):
    raise SystemExit("The release keystore and DEVARCHIVE_STORE_PASS are required.")

output = root.parent / "dist"
output.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=output) as temp:
    work = Path(temp)
    classes = work / "classes"
    classes.mkdir()
    apk = work / "app.apk"
    aapt = tools / "aapt2.exe"
    signer = tools / "lib/apksigner.jar"
    run(aapt, "compile", "--dir", "res", "-o", work / "resources.zip")
    run(aapt, "link", "-I", platform, "--manifest", "AndroidManifest.xml",
        "-o", apk, work / "resources.zip")
    run("javac", "--release", "11", "-encoding", "UTF-8", "-cp", platform,
        "-d", classes, "MainActivity.java", "DownloadFile.java")
    run("jar", "cf", work / "app.jar", "-C", classes, ".")
    run("java", "-cp", tools / "lib/d8.jar", "com.android.tools.r8.D8",
        "--release", "--lib", platform, "--min-api", "29", "--output", work, work / "app.jar")
    with zipfile.ZipFile(apk, "a") as archive:
        archive.write(work / "classes.dex", "classes.dex")
    run(tools / "zipalign.exe", "-f", "4", apk, work / "aligned.apk")
    signed = work / "DevArchive.apk"
    run("java", "-jar", signer, "sign", "--ks", key, "--ks-pass", "env:DEVARCHIVE_STORE_PASS",
        "--ks-key-alias", "devarchive", "--out", signed, work / "aligned.apk")
    run("java", "-jar", signer, "verify", "--verbose", "--print-certs", signed)
    signed.replace(root / "DevArchive.apk")
