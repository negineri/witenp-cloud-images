# witenp-cloud-images

Proxmox VE の仮想マシン向けに手を加えた cloud image を、GitHub Actions でビルドして確かめ、
GitHub Releases に記録するリポジトリ。配布は witenp の
[cloud-images.witenp.com](https://cloud-images.witenp.com/) が Release から取り込んで行う。

> これは witenp が作っている**非公式**のビルドです。各ディストリビューションの開発元や
> Proxmox Server Solutions GmbH とは関係が無く、それらが提供・推奨しているものではありません。
> Proxmox は Proxmox Server Solutions GmbH の登録商標です。

## イメージ

| 名前 | 内容 | 配布先 |
| --- | --- | --- |
| [debian-13-pve](images/debian-13-pve/) | Debian 13 に Proxmox VE のパッケージを入れた、入れ子の PVE の検証用 | <https://cloud-images.witenp.com/debian-13-pve/> |

各ビルドは [Releases](../../releases) に `<名前>/<YYYYMMDD-HHMM>` のタグで残る。Release には
イメージ (2 GiB 未満に分けたもの)、パッケージ一覧 (`.manifest`)、`SHA256SUMS`、
元にしたものとバージョンの記録 (`witenp-build-info.json`)、ビルドと確認の起動の
コンソールのログ (`logs.tar.gz`) を置く。ビルドの過程は [Actions](../../actions) で誰でも見られ、
イメージには [artifact attestation](../../attestations) (来歴の証明) を付ける。

```sh
# 配布先から
curl -O https://cloud-images.witenp.com/debian-13-pve/current/debian-13-pve-amd64.qcow2
curl -O https://cloud-images.witenp.com/debian-13-pve/current/SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing

# GitHub でビルドされたものかを確かめる (gh が要る)
gh attestation verify debian-13-pve-amd64.qcow2 --repo negineri/witenp-cloud-images
```

## 仕組み

```text
images/<名前>/image.toml (レシピ)
        │  6 時間ごと (と main への push、手動)
        ▼
plan.py ── 元にしたものの指紋を、最新の Release の witenp-build-info.json と比べる
        │  変わったか、rebuild.max_age_days を過ぎたイメージだけ
        ▼
build.py (GitHub のホスト型 runner、QEMU + KVM)
  1. 元の cloud image を取得し、チェックサムのファイルと照合
  2. その上に重ねたディスクで VM を起動し、cloud-init でレシピの build.script を流す
  3. virt-sysprep でインスタンスごとの状態を消し、qcow2 に圧縮
  4. 別のホスト名で verify.boots の数だけ起動し、verify-common.sh とレシピの
     verify.script で確かめる (SeaBIOS / OVMF、Proxmox と同じ形の固定 IP / DHCP)
        ▼
release.py ── Release <名前>/<ビルド> を作り、keep より古い Release を消す
        ▼
cloud-images.witenp.com (os1 の img01) が Release を取り込み、SHA256SUMS を照合して配る
```

元にしたもの: 元のイメージのチェックサム、`rebuild.watch` の URL の中身 (パッケージの
リポジトリの `Release` など)、レシピのディレクトリとゲスト側のスクリプト (`builder/guest/`)、
`build.py` の `BUILDER_VERSION`。

PR ではすべてのイメージをビルドして確かめるが、Release は作らない。

## イメージを足す

`images/<名前>/` に次を置く。名前は配布先のパスにもなる (`<ディストリビューション>-<バージョン>[-<用途>]`)。

| ファイル | 内容 |
| --- | --- |
| `image.toml` | レシピ。[debian-13-pve/image.toml](images/debian-13-pve/image.toml) に全項目がある |
| `build.script` に書いたスクリプト | ビルドの VM の中で root で流す。0 以外で終わると失敗。主なバージョンを `/var/lib/witenp-image/versions` に `key=value` で書くと、`witenp-build-info.json` と Release に載る |
| `verify.script` に書いたスクリプト | 確認の起動の中で流す。`. /root/witenp/lib.sh` して `check "<名前>" <コマンド>` を並べ、最後に `check_done` |
| `README.md` | 何を変えたか、なぜか、使い方 |

元の cloud image は cloud-init の NoCloud を読めること。パッケージ一覧は dpkg と rpm に
対応している。インスタンスごとの状態のうち、cloud-init の状態、SSH の鍵、machine-id、ログなどは
ビルダーが消す (`virt-sysprep` の既定の操作と `build.py` の `COMMON_DELETE`)。それ以外に
消すものと置き換えるファイルは `[sysprep]` に書く。

手元で試すには、KVM が使える Linux で root で動かす (`qemu-system-x86 qemu-utils
cloud-image-utils libguestfs-tools ovmf` が要る)。

```sh
sudo python3 builder/build.py images/<名前> --out out/<名前> --work /var/tmp/work
python3 builder/build.py images/<名前> --fingerprint   # 作り直しの判断に使う指紋
```

配布先 (cloud-images.witenp.com) で配るには、witenp のインフラのリポジトリで取り込む
イメージの一覧に足す。

## ライセンス

このリポジトリのスクリプトと設定は [MIT License](LICENSE)。イメージに含まれるソフトウェアは
それぞれのライセンスに従う。イメージは各ディストリビューションと Proxmox VE の公式の
バイナリパッケージを変更せずに入れたもので、ソースは各配布元から入手できる (イメージごとの
README と `.manifest` を参照)。
