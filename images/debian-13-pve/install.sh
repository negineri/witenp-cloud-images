#!/bin/bash
# Debian 13 の cloud image に Proxmox VE を入れる (debian-13-pve のビルドの手順)。
# builder/build.py がビルド用の VM を起動し、builder/guest/run.sh 経由でこれを流す。
#
# 手順は公式の「Install Proxmox VE on Debian 13 Trixie」に沿う
# (https://pve.proxmox.com/wiki/Install_Proxmox_VE_on_Debian_13_Trixie)。違いは次のとおり。
# - 再起動して PVE のカーネルで proxmox-ve を入れる手順を省く (ビルド後の確認の起動で、
#   PVE のカーネルでサービスが上がることを確かめる)
# - postfix は Local only にする
# - enterprise リポジトリ (購読が要る) は消し、no-subscription だけを残す
# - qemu-guest-agent を入れる
# - ネットワークは PVE と同じ ifupdown2 にそろえ、cloud-init の設定を読み込ませる
#
# ノード固有の状態 (pmxcfs の DB、証明書、SSH 鍵、machine-id など) は、VM を止めた後に
# ビルダーが virt-sysprep で消す (image.toml の [sysprep])。
set -euo pipefail
trap 'echo "失敗: $LINENO 行目" >&2' ERR

export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-y -q -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

# PVE の公開鍵。値は上記の手順のページに載っているもの
KEYRING=/usr/share/keyrings/proxmox-archive-keyring.gpg
KEYRING_URL=https://enterprise.proxmox.com/debian/proxmox-archive-keyring-trixie.gpg
KEYRING_SHA256=136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45

# pve-cluster の postinst が pmxcfs を起動するので、先にホスト名を引けるようにする
/usr/local/sbin/witenp-pve-network
systemctl enable witenp-pve-network.service

curl -fsSL -o "$KEYRING" "$KEYRING_URL"
echo "$KEYRING_SHA256  $KEYRING" | sha256sum -c -

cat >/etc/apt/sources.list.d/pve-no-subscription.sources <<'EOF'
Types: deb
URIs: http://download.proxmox.com/debian/pve
Suites: trixie
Components: pve-no-subscription
Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg
EOF

# PVE のカーネルは grub-pc を引き込み、その postinst は MBR に書くディスクを尋ねて
# 止まる。配るイメージには特定のディスクのパスを残せないので、空のまま続けさせる。
# ブートローダーは Debian の cloud image が書いたもの (BIOS と UEFI の両方) を使い続ける
debconf-set-selections <<'EOF'
postfix postfix/main_mailer_type select Local only
grub-pc grub-pc/install_devices multiselect
grub-pc grub-pc/install_devices_empty boolean true
EOF

apt-get update -q
apt-get "${APT_OPTS[@]}" full-upgrade
apt-get "${APT_OPTS[@]}" install proxmox-default-kernel
apt-get "${APT_OPTS[@]}" install proxmox-ve postfix open-iscsi chrony qemu-guest-agent \
	isc-dhcp-client

# Debian のカーネルと os-prober を消す (手順のページのとおり)
mapfile -t debian_kernels < <(dpkg-query -W -f '${Package}\n' 'linux-image-*' | grep -E '^linux-image-(amd64|cloud-amd64|6\.)' || true)
if [ "${#debian_kernels[@]}" -gt 0 ]; then
	apt-get "${APT_OPTS[@]}" purge "${debian_kernels[@]}"
fi
apt-get "${APT_OPTS[@]}" purge os-prober || true
apt-get "${APT_OPTS[@]}" autoremove --purge

# ブートローダーを入れ直す。Debian の cloud image では grub-cloud-amd64 が BIOS (MBR) と
# UEFI (EFI/debian と EFI/BOOT) の両方に grub を書く。PVE の署名済み grub は
# EFI/proxmox/grub.cfg を読むが、grub の更新で grub-cloud-amd64 が動いた時点では
# proxmox-ve.cfg (GRUB_DISTRIBUTOR="Proxmox VE") がまだ無く、EFI/debian にしか置かれず、
# UEFI では grub> で止まる。proxmox-ve を入れた後にやり直すと EFI/proxmox に置かれる
# (以後の grub の更新でも同じ場所に書く)
dpkg-reconfigure -f noninteractive grub-cloud-amd64
test -f /boot/efi/EFI/proxmox/grub.cfg

# enterprise リポジトリ (PVE と Ceph) はインストールで置かれるが、購読が無いと
# apt update がエラーになるので消す
rm -f /etc/apt/sources.list.d/pve-enterprise.sources /etc/apt/sources.list.d/pve-enterprise.list \
	/etc/apt/sources.list.d/ceph.sources /etc/apt/sources.list.d/ceph.list

# postfix の設定にビルド VM の名前を残さない (起動したホストの名前を使わせる)
postconf -X myhostname
postconf -e 'myorigin = $myhostname' 'mydestination = $myhostname, localhost.$mydomain, localhost'
rm -f /etc/mailname

# ネットワークを ifupdown2 (PVE が管理する /etc/network/interfaces) にそろえる。
# ifupdown2 が入ると cloud-init は netplan ではなく /etc/network/interfaces.d/50-cloud-init に
# 書くが、PVE が書き直した /etc/network/interfaces はそれを読まず、ビルド VM の NIC 名も
# 残している。lo と source の行だけにする (PVE は source の行を残す)。DNS は
# witenp-pve-network か dhclient が /etc/resolv.conf に書く (systemd-resolved は ifupdown2
# から DNS を受け取らないので外す。PVE の画面の DNS の設定も /etc/resolv.conf を書く)
cat >/etc/network/interfaces <<'END'
# PVE が管理する設定はこのファイルに書く。cloud-init が書く設定 (起動時のネットワーク)
# は interfaces.d/50-cloud-init にあり、下の source の行で読み込む
auto lo
iface lo inet loopback

source /etc/network/interfaces.d/*
END
# PVE が置く書き換え待ちの設定。残すと起動時に pvenetcommit.service が上の設定を
# これで置き換える
rm -f /etc/network/interfaces.new
apt-get "${APT_OPTS[@]}" purge netplan.io systemd-resolved
apt-get "${APT_OPTS[@]}" autoremove --purge
rm -rf /etc/netplan
systemctl disable systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service

# 主なバージョン (公開する witenp-build-info.json に載る)
cat >>/var/lib/witenp-image/versions <<END
pve_manager=$(dpkg-query -W -f '${Version}' pve-manager)
proxmox_ve=$(dpkg-query -W -f '${Version}' proxmox-ve)
kernel=$(ls /lib/modules | sort -V | tail -n 1)
debian=$(cat /etc/debian_version)
END

apt-get clean
