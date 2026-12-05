#!/usr/bin/env python3
"""Proxmox VE 向けの cloud image を 1 つビルドし、確かめて、配布物を出力する。

    build.py images/<名前> --out <出力先> [--work <作業ディレクトリ>]
    build.py images/<名前> --fingerprint

レシピ (images/<名前>/image.toml) に沿って次を行う。どのディストリビューションでも
同じ手順で、レシピが違うのはスクリプトと設定だけ。

1. 元の cloud image を取得し、チェックサムのファイルと照合する
2. その上に重ねたディスクで VM を QEMU (KVM) で起動し、cloud-init の runcmd で
   レシピの build.script を流す (builder/guest/run.sh 経由)。終わると VM が止まる
3. virt-sysprep でインスタンスごとの状態 (cloud-init の状態、SSH の鍵、machine-id、
   ログなど) とレシピの sysprep.delete を消し、sysprep.write のファイルを置き、
   qcow2 に圧縮する
4. できたイメージを別のホスト名で verify.boots の数だけ起動し、
   builder/guest/verify-common.sh とレシピの verify.script で確かめる。
   上書きディスクで起動するので、配るイメージは変わらない
5. <出力先> にイメージ、パッケージ一覧 (.manifest)、SHA256SUMS、
   witenp-build-info.json、各 VM のコンソールのログ (logs/) を置く

--fingerprint は、元にしたもの (元のイメージのチェックサム、rebuild.watch の中身、
レシピとゲスト側のスクリプト、BUILDER_VERSION) から作り直しの要否を判断する指紋を出す。

root で動かす (QEMU の KVM と libguestfs のため)。外部コマンドは qemu-system-x86_64 /
qemu-img (qemu-system-x86, qemu-utils)、cloud-localds (cloud-image-utils)、
virt-sysprep / virt-cat (libguestfs-tools)、OVMF (ovmf)。
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# ビルダーの処理の版。このファイルの処理を変えたら上げる (全イメージの作り直しの判定に
# 使う。レシピとゲスト側のスクリプトの変更は中身のハッシュで検出する)
BUILDER_VERSION = 1

GUEST_DIR = Path(__file__).resolve().parent / "guest"
USER_AGENT = "witenp-cloud-images-builder"
OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
OVMF_VARS = "/usr/share/OVMF/OVMF_VARS_4M.fd"

# VM の中の作業場所 (sysprep で消す)
GUEST_WORK = "/root/witenp"
GUEST_STATE = "/var/lib/witenp-image"

# virt-sysprep の既定の操作に加えて、どのイメージでも消すもの
COMMON_DELETE = [
    "/var/lib/cloud",
    GUEST_WORK,
    "/etc/hostname",
    "/var/lib/systemd/random-seed",
]

# 配布物に必ず添える注記
NOTE = (
    "非公式のビルド。各ディストリビューションの開発元や Proxmox Server Solutions GmbH とは"
    "関係が無い"
)

# QEMU のユーザーモードのネットワークの値
QEMU_MAC = "52:54:00:12:34:56"


def proxmox_network_config(kind):
    """Proxmox が ipconfig0 から作るのと同じ形の network-config (v1) を返す。

    Proxmox は必ず network-config を渡す (ip=dhcp でも IPv4 の DHCP だけを書く)。
    渡さないと cloud-init の既定で DHCPv6 も設定され、DHCPv6 の無いネットワーク
    (QEMU のユーザーモードなど) では dhclient -6 が待ち続けて起動が進まないことがある。
    """
    if kind == "static":
        subnet = {"type": "static", "address": "10.0.2.15/24", "gateway": "10.0.2.2"}
    elif kind == "dhcp":
        subnet = {"type": "dhcp4"}
    else:
        raise ValueError(f"network は static か dhcp: {kind}")
    return {
        "version": 1,
        "config": [
            {
                "type": "physical",
                "name": "eth0",
                "mac_address": QEMU_MAC,
                "subnets": [subnet],
            },
            {"type": "nameserver", "address": ["10.0.2.3"], "search": ["invalid"]},
        ],
    }


def log(msg):
    print(msg, flush=True)


def fetch_bytes(url, attempts=3):
    """小さなファイルを GET する。5xx と接続の失敗はしばらく待って取り直す。"""
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == attempts - 1:
                raise
            log(f"retry {url}: HTTP {e.code}")
        except urllib.error.URLError:
            if i == attempts - 1:
                raise
            log(f"retry {url}: connection error")
        time.sleep(30)


def download(url, dest, algorithm):
    """大きなファイルを落としながらハッシュを計算し、16 進で返す。"""
    h = hashlib.new(algorithm)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        while chunk := r.read(1024 * 1024):
            f.write(chunk)
            h.update(chunk)
    return h.hexdigest()


def hash_file(path, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def hash_tree(root):
    """ディレクトリの中のファイル (相対パスと中身) をまとめたハッシュ。"""
    h = hashlib.sha256()
    for path in sorted(p for p in Path(root).rglob("*") if p.is_file()):
        h.update(str(path.relative_to(root)).encode() + b"\0")
        h.update(hash_file(path).encode() + b"\0")
    return h.hexdigest()


def parse_sums(text):
    """SHA256SUMS / SHA512SUMS の中身を ファイル名 → ハッシュ にする。"""
    result = {}
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            result[parts[1].lstrip("*")] = parts[0]
    return result


def run(cmd, **kwargs):
    log("+ " + " ".join(str(c) for c in cmd))
    return subprocess.run([str(c) for c in cmd], check=True, **kwargs)


class Recipe:
    def __init__(self, image_dir):
        self.dir = Path(image_dir).resolve()
        self.name = self.dir.name
        self.conf = tomllib.loads((self.dir / "image.toml").read_text())
        self.output = self.conf["output"]
        self.stem = self.output.rsplit(".", 1)[0]

    def base_digest(self):
        base = self.conf["base"]
        sums = parse_sums(fetch_bytes(base["checksums"]).decode())
        filename = base["url"].rsplit("/", 1)[1]
        if filename not in sums:
            raise RuntimeError(f"{base['checksums']} に {filename} が無い")
        return sums[filename]

    def sources(self):
        """作り直しの判断に使う、元にしたもの一覧。"""
        watch = self.conf.get("rebuild", {}).get("watch", [])
        return {
            "builder_version": BUILDER_VERSION,
            "base_url": self.conf["base"]["url"],
            "base_digest": self.base_digest(),
            "watch_sha256": {
                url: hashlib.sha256(fetch_bytes(url)).hexdigest() for url in watch
            },
            "recipe_sha256": hash_tree(self.dir),
            "guest_sha256": hash_tree(GUEST_DIR),
        }


def fingerprint(sources):
    return hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()


def cloud_config(data):
    """cloud-config を書く。JSON は YAML として読めるので、そのまま JSON で出す。"""
    return "#cloud-config\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def make_seed(work, name, hostname, user_data, network_config):
    """NoCloud の seed (cidata の ISO) を作る。"""
    d = work / f"seed-{name}"
    d.mkdir()
    (d / "user-data").write_text(user_data)
    (d / "meta-data").write_text(
        json.dumps(
            {"instance-id": f"{name}-{int(time.time())}", "local-hostname": hostname}
        )
        + "\n"
    )
    cmd = ["cloud-localds", work / f"seed-{name}.iso", d / "user-data", d / "meta-data"]
    if network_config:
        (d / "network-config").write_text(json.dumps(network_config) + "\n")
        cmd[1:1] = ["--network-config", d / "network-config"]
    run(cmd)
    return work / f"seed-{name}.iso"


def guest_files(recipe, scripts):
    """cloud-init の write_files: ゲスト側の共通スクリプトとレシピのスクリプト・ファイル。"""
    entries = [
        {
            "path": f"{GUEST_WORK}/{p.name}",
            "content": p.read_text(),
            "permissions": "0755",
        }
        for p in sorted(GUEST_DIR.iterdir())
    ]
    for script in scripts:
        entries.append(
            {
                "path": f"{GUEST_WORK}/{script}",
                "content": (recipe.dir / script).read_text(),
                "permissions": "0755",
            }
        )
    return entries


def run_vm(disk, seed, console_log, vm, timeout, marker, uefi=False):
    """VM を起動して止まるまで待ち、コンソールの結果の行を返す。

    VM はユーザーモードのネットワーク (外へは NAT で出る) で、受ける口は開けない。
    結果は builder/guest/run.sh がコンソールに出す marker の行で受け取る。
    uefi が真なら OVMF で起動する (既定は SeaBIOS。Proxmox の VM の既定と同じ)。
    """
    firmware = []
    if uefi:
        efivars = disk.parent / f"{disk.stem}-efivars.fd"
        shutil.copyfile(OVMF_VARS, efivars)
        firmware = [
            "-drive", f"if=pflash,format=raw,readonly=on,file={OVMF_CODE}",
            "-drive", f"if=pflash,format=raw,file={efivars}",
        ]  # fmt: skip
    cmd = [
        "qemu-system-x86_64",
        "-machine", "q35,accel=kvm",
        "-cpu", "host",
        "-smp", str(vm["cpus"]),
        "-m", str(vm["memory_mb"]),
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{console_log}",
        "-no-reboot",
        "-drive", f"file={disk},if=virtio,format=qcow2,discard=unmap",
        "-drive", f"file={seed},if=virtio,format=raw,readonly=on",
        "-netdev", "user,id=n0",
        "-device", f"virtio-net-pci,netdev=n0,mac={QEMU_MAC}",
        # Proxmox が agent を有効にした VM に付けるのと同じポート
        "-chardev", f"socket,id=qga0,path={disk.parent / (disk.stem + '-qga.sock')},server=on,wait=off",
        "-device", "virtio-serial-pci",
        "-device", "virtserialport,chardev=qga0,name=org.qemu.guest_agent.0",
        *firmware,
    ]  # fmt: skip
    started = time.monotonic()
    try:
        run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"VM が {timeout} 秒で止まらなかった ({console_log})")
    log(f"VM が {int(time.monotonic() - started)} 秒で止まった")
    lines = console_log.read_text(errors="replace").splitlines()
    for line in lines:
        if f"{marker}-FAIL" in line:
            raise RuntimeError(f"VM の中で失敗した: {line.strip()} ({console_log})")
    for line in lines:
        if f"{marker}-OK" in line:
            return
    raise RuntimeError(f"VM が結果を返さずに止まった ({console_log})")


def build(recipe, base, work, out):
    conf = recipe.conf
    vm = conf["build"]
    logs = out / "logs"
    logs.mkdir(parents=True)

    # 1. 元のイメージの上に重ねたディスクで、ビルドの VM を起動する
    disk = work / "build.qcow2"
    run(
        [
            "qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", base,
            disk, f"{vm['disk_size_gb']}G",
        ]
    )  # fmt: skip
    files = guest_files(recipe, [vm["script"]])
    for path, spec in vm.get("files", {}).items():
        files.append(
            {
                "path": path,
                "content": (recipe.dir / spec["src"]).read_text(),
                "permissions": spec.get("mode", "0644"),
            }
        )
    user_data = cloud_config(
        {
            "hostname": "image-build",
            "fqdn": "image-build.invalid",
            "manage_etc_hosts": True,
            "write_files": files,
            "runcmd": [
                [f"{GUEST_WORK}/run.sh", "build", f"{GUEST_WORK}/{vm['script']}"]
            ],
        }
    )
    # ビルドは network-config を渡さない (元のイメージの既定のネットワークで動かす)
    seed = make_seed(work, "build", "image-build", user_data, None)
    run_vm(disk, seed, logs / "console-build.log", vm, vm["timeout"], "WITENP-BUILD")

    # 2. インスタンスごとの状態を消し、レシピのファイルを置く
    sysprep = conf.get("sysprep", {})
    cmd = ["virt-sysprep", "-a", disk]
    for path in COMMON_DELETE + sysprep.get("delete", []):
        cmd += ["--delete", path]
    for i, (path, content) in enumerate(sysprep.get("write", {}).items()):
        local = work / f"sysprep-write-{i}"
        local.write_text(content)
        # 消してから置く (symlink の先に書かないように)
        cmd += ["--delete", path, "--upload", f"{local}:{path}"]
    cmd += ["--truncate", "/etc/machine-id"]
    run(cmd)

    # 3. 圧縮し、パッケージ一覧と主なバージョンを取り出す
    image = out / recipe.output
    run(["qemu-img", "convert", "-c", "-O", "qcow2", disk, image])
    disk.unlink()
    (out / f"{recipe.stem}.manifest").write_text(
        run(
            ["virt-cat", "-a", image, f"{GUEST_STATE}/manifest"],
            capture_output=True,
            text=True,
        ).stdout
    )
    versions = dict(
        line.split("=", 1)
        for line in run(
            ["virt-cat", "-a", image, f"{GUEST_STATE}/versions"],
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        if "=" in line
    )

    # 4. 別のホスト名で起動して確かめる
    verify = conf["verify"]
    results = []
    for boot in verify["boots"]:
        tag = f"{boot['firmware']}-{boot['network']}"
        overlay = work / f"verify-{tag}.qcow2"
        run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", image, overlay])
        hostname = f"verify-{tag}"
        user_data = cloud_config(
            {
                "hostname": hostname,
                "fqdn": f"{hostname}.invalid",
                "manage_etc_hosts": True,
                "write_files": guest_files(recipe, [verify["script"]]),
                "runcmd": [
                    [
                        f"{GUEST_WORK}/run.sh",
                        "verify",
                        f"{GUEST_WORK}/verify-common.sh",
                        f"{GUEST_WORK}/{verify['script']}",
                    ]
                ],
            }
        )
        seed = make_seed(
            work, f"verify-{tag}", hostname, user_data,
            proxmox_network_config(boot["network"]),
        )  # fmt: skip
        run_vm(
            overlay, seed, logs / f"console-verify-{tag}.log", vm,
            verify["timeout"], "WITENP-VERIFY", uefi=boot["firmware"] == "uefi",
        )  # fmt: skip
        overlay.unlink()
        results.append(tag)
    return versions, results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image_dir", help="images/<名前>")
    parser.add_argument("--out", help="配布物の出力先 (空か無いディレクトリ)")
    parser.add_argument("--work", default="work", help="作業ディレクトリ")
    parser.add_argument(
        "--fingerprint",
        action="store_true",
        help="作り直しの判断に使う指紋を出して終わる",
    )
    args = parser.parse_args()

    recipe = Recipe(args.image_dir)
    sources = recipe.sources()
    fp = fingerprint(sources)
    if args.fingerprint:
        print(json.dumps({"fingerprint": fp, "sources": sources}, indent=2))
        return 0
    if not args.out:
        parser.error("--out が要る")

    # 確認の上書きディスクは元のイメージを絶対パスで指す (相対だと上書きの場所から解決される)
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise RuntimeError(f"{out} が空でない")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(args.work).resolve() / recipe.name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # 元のイメージを取得して照合する
    base_conf = recipe.conf["base"]
    base = work / "base.qcow2"
    digest = download(base_conf["url"], base, base_conf["algorithm"])
    if digest != sources["base_digest"]:
        raise RuntimeError(f"{base_conf['url']}: チェックサムが合わない")

    now = datetime.now(timezone.utc)
    versions, verified = build(recipe, base, work, out)

    names = [recipe.output, f"{recipe.stem}.manifest"]
    (out / "SHA256SUMS").write_text(
        "".join(f"{hash_file(out / n)} *{n}\n" for n in names)
    )
    run_url = None
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (
            f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
            f"/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        )
    info = {
        "name": recipe.name,
        "title": recipe.conf["title"],
        "build": now.strftime("%Y%m%d-%H%M"),
        "built_at": now.isoformat(timespec="seconds"),
        "fingerprint": fp,
        "sources": sources,
        "versions": versions,
        "verified_boots": verified,
        "commit": os.environ.get("GITHUB_SHA"),
        "run_url": run_url,
        "note": NOTE,
    }
    (out / "witenp-build-info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n"
    )
    shutil.rmtree(work)
    log(f"built {recipe.name} {info['build']} {versions}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
