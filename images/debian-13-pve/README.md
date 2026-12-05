# debian-13-pve

Debian 13 (trixie) の公式 cloud image (genericcloud) に、Proxmox VE のパッケージ
(no-subscription リポジトリ) を入れたイメージ。Proxmox VE の仮想マシンとして起動すると、
cloud-init で与えたホスト名の単独のノードとして PVE が動く。入れ子の PVE で、PVE 自体の
検証 (設定やツールの試験、バージョン上げ) をするためのもの。

> 非公式のビルドで、Proxmox Server Solutions GmbH とは関係がありません。本番で Proxmox VE を
> 使うときは、公式の [ISO インストーラー](https://www.proxmox.com/en/downloads) を使ってください。

配布先: <https://cloud-images.witenp.com/debian-13-pve/>

## 使い方

- 入れ子で KVM の仮想マシンを動かすなら、VM の CPU の種別を `host` にする (ホストで nested が
  有効なこと)。既定の CPU の種別のままでも LXC のコンテナは動く
- `ipconfig0` の固定 IP と DHCP のどちらでもよい。SeaBIOS と OVMF のどちらでも起動する
- ディスクは 10 GB。取り込んだ後に広げると、起動時に cloud-init がルートを伸ばす
- Web UI (`https://<IP>:8006`) は `root@pam` でログインする。イメージに root のパスワードは
  無いので、cloud-init で設定するか、ログイン後に `sudo passwd root` で付ける
- ネットワークは PVE と同じ ifupdown2。cloud-init が書いた NIC の設定は
  `/etc/network/interfaces.d/50-cloud-init` にあり、`/etc/network/interfaces` から読み込む
  (PVE の画面からは編集できない)。入れ子の VM のネットワークは、この NIC を使わずに作るのが
  簡単 (NIC を持たない `vmbr0` と SNAT、または SDN の Simple ゾーン)
- リポジトリは no-subscription だけが有効

## 公式の手順からの調整

[Install Proxmox VE on Debian 13 Trixie](https://pve.proxmox.com/wiki/Install_Proxmox_VE_on_Debian_13_Trixie)
を [install.sh](install.sh) で流す。イメージとして配るために次を足している。どれも試して
必要と分かったもの。

- **ノード固有の状態を消す。** pmxcfs の DB (`/var/lib/pve-cluster/config.db`) には CA、ノードの
  証明書、authkey、root の SSH 鍵が入っている。残すと全クローンが同じ CA の鍵を持つ。DB を消して
  おくと、初回の起動で pve-cluster が空の DB を作り、`pvecm updatecerts` が作り直す。rrdcached の
  データ、iSCSI の initiator 名、postfix の `myhostname` も消す
- **ホスト名を引けるようにする。** PVE はホスト名がループバックでないアドレスに引けないと
  pve-cluster が起動しない。cloud-init は起動のたびに `/etc/hosts` を書き直してホスト名を
  `127.0.1.1` に向ける (Proxmox が渡す user-data は `manage_etc_hosts: true`)。
  [witenp-pve-network](files/witenp-pve-network) が、cloud-init の後、pve-cluster の前に
  既定経路のアドレスへ向け直す
- **ネットワークを ifupdown2 にそろえる。** PVE を入れると ifupdown2 が入り、cloud-init は
  netplan ではなく `/etc/network/interfaces.d/50-cloud-init` に書くようになる。ところが PVE が
  書き直す `/etc/network/interfaces` はそれを読まず、ビルド VM の NIC 名が残る。さらに PVE が置く
  `/etc/network/interfaces.new` を、起動時に `pvenetcommit.service` が戻す。`/etc/network/interfaces`
  を lo と `source /etc/network/interfaces.d/*` だけにし (PVE は source の行を残す)、`.new` を消す。
  netplan.io と systemd-resolved は外し、systemd-networkd は止める
- **DNS。** ifupdown2 は `dns-nameservers` を反映しない。DHCP のときは dhclient が
  `/etc/resolv.conf` を書く。固定 IP のときは、`/etc/resolv.conf` に nameserver が無ければ
  witenp-pve-network が cloud-init の設定から書く。一度書いた後は触らない (PVE の画面の DNS の
  設定が `/etc/resolv.conf` を書くため)
- **grub。** PVE のカーネルは grub-pc を引き込み、その postinst は MBR に書くディスクを尋ねて
  止まる。配るイメージに特定のディスクのパスは残せないので、`grub-pc/install_devices_empty` を
  preseed して空のまま続けさせる。ブートローダーは Debian の cloud image と同じく
  grub-cloud-amd64 が BIOS と UEFI の両方に書く。ただし PVE の署名済み grub は
  `EFI/proxmox/grub.cfg` を読むのに、grub の更新で grub-cloud-amd64 が動いた時点では
  `proxmox-ve.cfg` (`GRUB_DISTRIBUTOR="Proxmox VE"`) がまだ無く、`EFI/debian` にしか置かれない
  (UEFI で `grub>` で止まる)。proxmox-ve を入れた後に `dpkg-reconfigure grub-cloud-amd64` で
  やり直す
- **リポジトリ。** インストールで置かれる enterprise リポジトリ (PVE と Ceph) は、購読が無いと
  `apt update` がエラーになるので消す
- 公式の手順の「PVE のカーネルで再起動してから proxmox-ve を入れる」は省く。確認の起動で、
  PVE のカーネルでサービスが上がることを確かめている
- qemu-guest-agent と isc-dhcp-client (ifupdown2 の DHCP に要る) を入れる

[verify.sh](verify.sh) で確かめること: PVE のカーネルで起動したこと、PVE のサービス・networking・
qemu-guest-agent・witenp-pve-network が動いていること、ホスト名が IPv4 のアドレスに引けること、
netplan と systemd-resolved が無いこと、`/etc/pve/nodes` がその VM の名前だけなこと、証明書と CA が
その起動で作られたこと、`pvesh` が答えること、enterprise リポジトリが無いこと
(共通の確認は [verify-common.sh](../../builder/guest/verify-common.sh))。

## ソース

Proxmox VE は AGPLv3。各パッケージのソースは [git.proxmox.com](https://git.proxmox.com/)、Debian の
パッケージは [sources.debian.org](https://sources.debian.org/) (過去のバージョンは
[snapshot.debian.org](https://snapshot.debian.org/)) にある。入っているパッケージとバージョンは
各ビルドの `.manifest`。
