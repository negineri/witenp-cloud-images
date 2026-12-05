#!/usr/bin/env python3
"""作り直すイメージを選び、GitHub Actions の matrix として出す。

    plan.py [--only <名前>] [--force]

images/ の各レシピについて、元にしたものの指紋 (build.py --fingerprint と同じ) を
最新の Release の witenp-build-info.json と比べ、違うか、最新のビルドが
rebuild.max_age_days より古ければ作り直す。結果は GITHUB_OUTPUT の matrix
(["debian-13-pve", ...] の JSON) と、標準出力の理由。
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import releases  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def needs_build(recipe, repo):
    fp = build.fingerprint(recipe.sources())
    latest = next(iter(releases.list_builds(repo, recipe.name)), None)
    if latest is None:
        return "まだ Release が無い"
    info = releases.build_info(latest)
    if not info:
        return f"{latest['tag_name']} に witenp-build-info.json が無い"
    if info["fingerprint"] != fp:
        return f"元が変わった ({latest['tag_name']} から)"
    built = datetime.fromisoformat(info["built_at"])
    age = (datetime.now(timezone.utc) - built).total_seconds() / 86400
    max_age = recipe.conf.get("rebuild", {}).get("max_age_days")
    if max_age and age >= max_age:
        return f"最新の {latest['tag_name']} から {age:.1f} 日たった"
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="このイメージだけを対象にする")
    parser.add_argument("--force", action="store_true", help="変わっていなくても作る")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]

    names = []
    found = False
    for image_dir in sorted((ROOT / "images").iterdir()):
        if not (image_dir / "image.toml").exists():
            continue
        if args.only and image_dir.name != args.only:
            continue
        found = True
        recipe = build.Recipe(image_dir)
        reason = "指定で作り直す" if args.force else needs_build(recipe, repo)
        print(f"{recipe.name}: {reason or '変わっていない'}")
        if reason:
            names.append(recipe.name)
    if args.only and not found:
        raise SystemExit(f"images/{args.only}/image.toml が無い")

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"matrix={json.dumps(names)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
