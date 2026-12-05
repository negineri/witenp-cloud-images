#!/bin/bash
# debian-13-pve の確認 (builder/guest/verify-common.sh の後に流す)。
#
# - PVE のカーネルで起動し、PVE のサービスが動いている
# - ホスト名が既定経路のアドレスに引ける (witenp-pve-network。pve-cluster の前提)
# - pmxcfs のノードがこの VM の名前 1 つだけで、証明書と CA がこの起動で作られている
#   (ビルド VM のものが焼き込まれていない)
# - ネットワークが ifupdown2 で、enterprise リポジトリが無い
set -uo pipefail
. /root/witenp/lib.sh

# pve-cluster の後に pveproxy が証明書を待って上がるまで待つ
for _ in $(seq 1 90); do
	systemctl is-active --quiet pveproxy && break
	sleep 2
done

host=$(hostname -s)
ip=$(primary_ipv4)

check "PVE のカーネルで起動した ($(uname -r))" bash -c 'uname -r | grep -q -- -pve$'
for unit in witenp-pve-network networking pve-cluster pvedaemon pveproxy pvestatd pve-firewall pvescheduler qemu-guest-agent; do
	check "$unit が動いている" systemctl is-active --quiet "$unit"
done
# getent hosts は IPv6 を先に引き、nss-myhostname のリンクローカルを返すので IPv4 で見る
check "ホスト名が $ip に引ける" bash -c "getent ahostsv4 $host | grep -qw '$ip'"
check "netplan と systemd-resolved が入っていない" \
	bash -c '! dpkg -s netplan.io systemd-resolved 2>/dev/null | grep -q "^Status: install ok"'
check "/etc/network/interfaces が interfaces.d を読む" \
	grep -q '^source /etc/network/interfaces.d/' /etc/network/interfaces
check "/etc/pve/nodes がこの VM ($host) だけ" bash -c "[ \"\$(ls /etc/pve/nodes)\" = '$host' ]"
check "pve-ssl.pem が $host に発行されている" \
	bash -c "openssl x509 -in /etc/pve/local/pve-ssl.pem -noout -subject | grep -q '$host'"
check "pve-root-ca.pem がこの起動で作られた" \
	bash -c "[ \"\$(stat -c %Y /etc/pve/pve-root-ca.pem)\" -ge $(boot_epoch) ]"
check "pvesh が答える" pvesh get /version
check "enterprise リポジトリが無い" bash -c '! grep -rqs enterprise.proxmox.com /etc/apt/sources.list.d/'

if ! check_done; then
	# 調べるための材料をコンソールに出す
	echo "--- /etc/hosts"
	cat /etc/hosts
	echo "--- /etc/resolv.conf"
	cat /etc/resolv.conf
	echo "--- /etc/network/interfaces.d"
	cat /etc/network/interfaces.d/*
	journalctl -b --no-pager -o short-monotonic -u witenp-pve-network -u networking -u pve-cluster | tail -n 40
	exit 1
fi
