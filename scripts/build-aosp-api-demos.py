#!/usr/bin/env python3
"""Build the pinned AOSP sample with the Android SDK and a local fixture key."""

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "fixtures/m9/aosp-api-demos.lock.json"


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_input(data, entry):
    if "sha256" in entry:
        return hashlib.sha256(data).hexdigest() == entry["sha256"]
    # Gitiles can repack the same tree with different tar metadata. Pin the
    # sorted list of original file paths and content hashes.
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as source:
        for member in source:
            if member.isdir():
                continue
            if not member.isfile() or member.name in files:
                return False
            with source.extractfile(member) as stream:
                files[member.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    index = json.dumps(sorted(files.items()), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(index).hexdigest() == entry["tree_sha256"]


def fetch_inputs(inputs, cache):
    cache.mkdir(parents=True, exist_ok=True)
    for name, entry in inputs.items():
        path = cache / name
        if path.is_file() and verify_input(path.read_bytes(), entry):
            continue
        with urllib.request.urlopen(entry["url"], timeout=90) as response:
            data = response.read(50 * 1024 * 1024 + 1)
        if len(data) > 50 * 1024 * 1024:
            raise ValueError(f"Unexpected input size for {name}")
        if entry.get("encoding") == "base64":
            data = base64.b64decode(data)
        if not verify_input(data, entry):
            raise ValueError(f"SHA-256 mismatch for {name}")
        # Each build stages its own download before publishing it to the cache.
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temp:
            temp.write(data)
        Path(temp.name).replace(path)


def extract(archive, destination):
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        if not all(member.isfile() or member.isdir() for member in members):
            raise ValueError(f"Unexpected entry type in {archive}")
        source.extractall(destination, members=members, filter="data")


def run(*args, capture=False):
    return subprocess.run(
        [str(arg) for arg in args], check=True, encoding="utf-8",
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def build(tools, lock, cache, work):
    def tool(name):
        return tools / (f"{name}.exe" if os.name == "nt" else name)

    src = work / "src"
    extract(cache / "api-demos.tar.gz", src)
    telephony = work / "telephony-src"
    extract(cache / "telephony-mms.tar.gz", telephony / "com/google/android/mms")
    sdk = cache / "android.jar"
    support = sorted(cache / name for name in lock["inputs"]
                     if name.startswith("android-support-"))
    generated, classes, dex = (work / name for name in ("generated", "classes", "dex"))
    for folder in (generated, classes, dex):
        folder.mkdir()

    resources, unsigned = work / "resources.zip", work / "unsigned.apk"
    run(tool("aapt2"), "compile", "--dir", src / "res", "-o", resources)
    run(tool("aapt2"), "link", "-o", unsigned, "-I", sdk,
        "--manifest", src / "AndroidManifest.xml", "--java", generated,
        "-A", src / "assets", resources)
    java_src = src / "src"
    for name in ("IRemoteService", "IRemoteServiceCallback", "ISecondary"):
        run(tool("aidl"), "--lang=java", f"-I{java_src}", f"-o{generated}",
            java_src / "com/example/android/apis/app" / f"{name}.aidl")
    java = sorted(java_src.rglob("*.java")) + sorted(generated.rglob("*.java"))
    # Android.mk links telephony-common as a platform library. javac can read
    # its original MMS sources through -sourcepath without packaging its code.
    args = ["-source", "8", "-target", "8", "-encoding", "UTF-8",
            "-bootclasspath", sdk, "-classpath", os.pathsep.join(map(str, support)),
            "-sourcepath", telephony, "-implicit:none", "-d", classes, *java]
    javac_args = work / "javac.txt"
    javac_args.write_text(
        "\n".join(json.dumps(str(arg).replace("\\", "/"), ensure_ascii=False) for arg in args),
        encoding="utf-8",
    )
    run("javac", f"@{javac_args}")
    app_classes = work / "app-classes.jar"
    run("jar", "--create", "--file", app_classes, "-C", classes, ".")
    run("java", "-cp", tools / "lib/d8.jar", "com.android.tools.r8.D8",
        "--min-api", lock["min_sdk"], "--lib", sdk, "--output", dex, app_classes, *support)
    dexes = sorted(dex.glob("classes*.dex"))
    if not dexes:
        raise ValueError("D8 did not produce DEX")
    with zipfile.ZipFile(unsigned, "a", compression=zipfile.ZIP_DEFLATED) as apk:
        for entry in dexes:
            apk.write(entry, entry.name)

    key, aligned, signed = (work / name for name in ("fixture.p12", "aligned.apk", "ApiDemos.apk"))
    run("keytool", "-genkeypair", "-keystore", key, "-storetype", "PKCS12",
        "-alias", "fixture", "-storepass", "android", "-keyalg", "RSA", "-keysize",
        2048, "-validity", 3650, "-dname", "CN=AndroSwitch API Demos Test Only")
    run(tool("zipalign"), "-f", 4, unsigned, aligned)
    signer = ("java", "-jar", tools / "lib/apksigner.jar")
    run(*signer, "sign", "--ks", key, "--ks-key-alias", "fixture", "--ks-pass",
        "pass:android", "--out", signed, aligned)
    verification = run(*signer, "verify", "--verbose", "--print-certs", signed, capture=True)
    badging = run(tool("aapt2"), "dump", "badging", signed, capture=True)
    expected = (f"package: name='{lock['package']}'", f"minSdkVersion:'{lock['min_sdk']}'",
                f"targetSdkVersion:'{lock['target_sdk']}'",
                f"launchable-activity: name='{lock['entry_activity']}'")
    if not all(any(line.startswith(prefix) for line in badging.splitlines())
               for prefix in expected):
        raise ValueError("Packaged manifest differs from the fixture lock")
    (work / "build-receipt.json").write_text(json.dumps({
        "schema_version": 1,
        "source_lock": LOCK.relative_to(ROOT).as_posix(),
        "source_lock_sha256": sha256(LOCK),
        "build_script_sha256": sha256(Path(__file__)),
        "source_modifications": False,
        "build_tools": lock["build_tools"],
        "javac": run("javac", "-version", capture=True).strip(),
        "compile_sdk": 26,
        "package": lock["package"],
        "entry_activity": lock["entry_activity"],
        "min_sdk": lock["min_sdk"],
        "target_sdk": lock["target_sdk"],
        "source_java_files": len(list(java_src.rglob("*.java"))),
        "apk_bytes": signed.stat().st_size,
        "apk_sha256": sha256(signed),
        "dex_sha256": {entry.name: sha256(entry) for entry in dexes},
        "signature_verification": verification.splitlines(),
    }, indent=2) + "\n", encoding="utf-8")
    return signed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_sdk = os.environ.get("ANDROID_HOME")
    if default_sdk is None and os.name == "nt":
        default_sdk = Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk"
    parser.add_argument("--android-sdk", type=Path, default=default_sdk)
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if not args.android_sdk:
        parser.error("set ANDROID_HOME or pass --android-sdk")
    tools = args.android_sdk.resolve() / "build-tools" / lock["build_tools"]
    if not (tools / "lib/d8.jar").is_file():
        parser.error(f"install Android SDK Build-Tools {lock['build_tools']} in {args.android_sdk}")
    output = ROOT / "local-artifacts/m9/aosp-api-demos"
    cache = output / "inputs"
    fetch_inputs(lock["inputs"], cache)
    work = Path(tempfile.mkdtemp(prefix="build-", dir=output))
    print(build(tools, lock, cache, work))


if __name__ == "__main__":
    main()
