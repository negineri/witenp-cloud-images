"""GitHub Releases とのやりとり (plan.py と release.py が使う)。

ビルドは 1 つずつ、タグ <イメージの名前>/<YYYYMMDD-HHMM> の Release になる。
イメージは 2 GiB 未満のファイルしか置けないので、PART_SIZE ごとに分けて
<ファイル名>.partNN として置く (SHA256SUMS は分ける前のファイルの値)。
"""

import json
import os
import urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
PART_SIZE = 1024 * 1024 * 1024


def _get(url):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "witenp-cloud-images-builder",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(
        urllib.request.Request(url, headers=headers), timeout=60
    ) as r:
        return r.read()


def list_builds(repo, name):
    """イメージの Release を新しい順に返す (下書きは除く)。"""
    builds = []
    page = 1
    while True:
        items = json.loads(
            _get(f"{API}/repos/{repo}/releases?per_page=100&page={page}")
        )
        if not items:
            break
        builds += [
            r for r in items if r["tag_name"].startswith(f"{name}/") and not r["draft"]
        ]
        page += 1
    return sorted(builds, key=lambda r: r["tag_name"], reverse=True)


def build_info(release):
    """Release に置いた witenp-build-info.json を読む。無ければ None。"""
    for asset in release["assets"]:
        if asset["name"] == "witenp-build-info.json":
            return json.loads(_get(asset["browser_download_url"]))
    return None
