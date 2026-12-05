#!/usr/bin/env python3
"""build.py の出力を GitHub Release として公開し、古い Release を消す。

    release.py <出力先> [--dry-run]

タグは <イメージの名前>/<ビルド> (witenp-build-info.json の name と build)。
イメージは releases.PART_SIZE ごとに分けて置く (GitHub は 2 GiB 未満のファイルしか
置けない)。ほかに .manifest、SHA256SUMS、witenp-build-info.json、コンソールのログ
(logs.tar.gz) を置く。レシピの keep より古い Release はタグごと消す。
gh (GitHub CLI) を使う。
"""

import argparse
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import releases  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# 配布先 (os1 の img01)。ここが Release から取り込んで配る
MIRROR = "https://cloud-images.witenp.com"


def split(path, size):
    parts = []
    with open(path, "rb") as f:
        i = 0
        while chunk := f.read(size):
            part = path.with_name(f"{path.name}.part{i:02d}")
            part.write_bytes(chunk)
            parts.append(part)
            i += 1
    return parts


def notes(info, recipe, sums):
    name, build_name = info["name"], info["build"]
    image = recipe.output
    lines = [
        f"# {info['title']} — {build_name}",
        "",
        f"> {info['note']}",
        "",
        f"配布先: {MIRROR}/{name}/{build_name}/ (最新は {MIRROR}/{name}/current/)",
        "",
        "| 項目 | 値 |",
        "| --- | --- |",
        *(f"| {k} | `{v}` |" for k, v in info["versions"].items()),
        f"| 元のイメージ | {info['sources']['base_url']} |",
        f"| 確認した起動 | {', '.join(info['verified_boots'])} |",
        f"| ビルドの実行 | {info['run_url'] or '-'} |",
        f"| コミット | `{info['commit'] or '-'}` |",
        "",
        "```text",
        sums.rstrip(),
        "```",
        "",
        f"この Release の `{image}` は {releases.PART_SIZE // 1024**3} GiB ごとに分けてある"
        " (GitHub に置けるのは 1 ファイル 2 GiB 未満のため)。つなげてから確かめる:",
        "",
        "```sh",
        f"cat {image}.part* > {image}",
        "sha256sum -c SHA256SUMS",
        "```",
        "",
        "確認の起動で何を確かめたかは `logs.tar.gz` のコンソールのログ"
        " (`verify ok:` / `verify NG:` の行) にある。",
    ]
    return "\n".join(lines) + "\n"


def gh(*args, dry_run=False):
    print("+ gh " + " ".join(str(a) for a in args), flush=True)
    if not dry_run:
        subprocess.run(["gh", *[str(a) for a in args]], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", help="build.py の --out")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    repo = os.environ["GITHUB_REPOSITORY"]

    info = json.loads((out / "witenp-build-info.json").read_text())
    recipe = build.Recipe(ROOT / "images" / info["name"])
    tag = f"{info['name']}/{info['build']}"
    sums = (out / "SHA256SUMS").read_text()

    parts = split(out / recipe.output, releases.PART_SIZE)
    logs = out / "logs.tar.gz"
    with tarfile.open(logs, "w:gz") as tar:
        tar.add(out / "logs", arcname="logs")
    notes_file = out / "release-notes.md"
    notes_file.write_text(notes(info, recipe, sums))

    assets = [
        *parts,
        out / f"{recipe.stem}.manifest",
        out / "SHA256SUMS",
        out / "witenp-build-info.json",
        logs,
    ]
    gh(
        "release", "create", tag, *assets,
        "--repo", repo,
        "--title", f"{info['name']} {info['build']}",
        "--notes-file", notes_file,
        "--target", info["commit"] or "main",
        # イメージごとに Release が並ぶので、どれも「Latest」にしない
        "--latest=false",
        dry_run=args.dry_run,
    )  # fmt: skip

    keep = recipe.conf.get("keep", 3)
    for old in releases.list_builds(repo, info["name"])[keep:]:
        gh(
            "release", "delete", old["tag_name"], "--repo", repo,
            "--cleanup-tag", "--yes", dry_run=args.dry_run,
        )  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
