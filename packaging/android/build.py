"""Build and sign the universal QuantFlow APK with the Android SDK, JDK and Python 3."""

import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
from zipfile import ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parent
KEY_DIR = Path.home() / ".local" / "share" / "quantflow-android-signing"


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def signing_files(initialize):
    """Never silently generate a different identity for an update."""
    keystore = KEY_DIR / "release.p12"
    password = KEY_DIR / "release.pass"
    if initialize:
        if KEY_DIR.exists():
            raise SystemExit("Signing directory already exists. Omit --init-key to reuse it.")
        KEY_DIR.mkdir(mode=0o700, parents=True)
        with password.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_hex(32) + "\n")
        run(
            "keytool", "-genkeypair", "-noprompt", "-storetype", "PKCS12",
            "-keystore", keystore, "-storepass:file", password,
            "-alias", "quantflow", "-keyalg", "RSA", "-keysize", "3072",
            "-validity", "12000", "-dname", "CN=QuantFlow, O=QuantFlow",
        )
    for path in (KEY_DIR, keystore, password):
        if not path.exists():
            raise SystemExit("Restore the signing files or use --init-key for the first build.")
        if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid():
            raise SystemExit("Signing directory and files must be private and owned by this user.")
    return keystore, password


def build():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", nargs="?", type=Path, default=ROOT.parent / "mobile/index.html",
                        help="Self-contained HTML file (defaults to packaging/mobile/index.html)")
    parser.add_argument("--output", type=Path,
                        default=Path("/tmp/qf-release/QuantFlow-0.1.0-android.apk"))
    parser.add_argument("--init-key", action="store_true", help="First build on a new signing identity")
    args = parser.parse_args()
    if args.output.suffix != ".apk" or not args.html.is_file() or args.html.stat().st_size == 0:
        parser.error("Provide an existing HTML file and an .apk output path")

    sdk = Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or
               Path.home() / "Library/Android/sdk")
    tools = sdk / "build-tools/36.0.0"
    android = sdk / "platforms/android-36/android.jar"
    if not android.is_file() or not (tools / "apksigner").is_file():
        raise SystemExit("Set ANDROID_HOME to a local SDK with API 36 and Build Tools 36.0.0")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="quantflow-android-") as tmp:
        work = Path(tmp)
        assets = work / "assets"
        classes = work / "classes"
        assets.mkdir()
        classes.mkdir()
        shutil.copyfile(args.html, assets / "index.html")
        run(tools / "aapt2", "compile", "--dir", ROOT / "res", "-o", work / "resources.zip")
        unsigned = work / "unsigned.apk"
        run(tools / "aapt2", "link", "--manifest", ROOT / "AndroidManifest.xml", "--java", work,
            "-I", android, "-A", assets, "-o", unsigned, work / "resources.zip")
        bootclasspath = os.pathsep.join([str(android), str(tools / "core-lambda-stubs.jar")])
        run("javac", "-source", "8", "-target", "8", "-encoding", "UTF-8", "-g:none",
            "-bootclasspath", bootclasspath, "-d", classes, *work.rglob("R.java"),
            *sorted((ROOT / "src").glob("*.java")))
        run(tools / "d8", "--release", "--min-api", "26", "--lib", android,
            "--output", work, *sorted(classes.rglob("*.class")))
        with ZipFile(unsigned, "a") as apk:
            apk.write(work / "classes.dex", "classes.dex", compress_type=ZIP_STORED)
        aligned = work / "aligned.apk"
        run(tools / "zipalign", "-f", "4", unsigned, aligned)
        keystore, password = signing_files(args.init_key)
        signed = work / "signed.apk"
        run(tools / "apksigner", "sign", "--ks", keystore, "--ks-key-alias", "quantflow",
            "--ks-pass", "file:" + str(password), "--v4-signing-enabled", "false",
            "--out", signed, aligned)
        run(tools / "apksigner", "verify", "--verbose", signed)
        run(tools / "zipalign", "-c", "4", signed)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(signed, args.output)
        print("Verified APK:", args.output)


if __name__ == "__main__":
    build()
