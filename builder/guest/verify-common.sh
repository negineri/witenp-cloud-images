#!/bin/bash
# どのイメージにも当てはまる確認。確認の起動のたびに、レシピの確認より先に流す。
# インスタンスごとの状態がイメージに焼き込まれておらず、初回起動で作られることを見る。
set -uo pipefail
. /root/witenp/lib.sh

state=/var/lib/witenp-image

check "ホスト名が cloud-init で与えたもの ($(hostname -s))" \
	bash -c '[ "$(hostname -s)" = "$(cloud-init query local_hostname)" ]'
check "machine-id がビルドのものと違う" \
	bash -c "[ -s /etc/machine-id ] && [ \"\$(cat /etc/machine-id)\" != \"\$(cat $state/build-machine-id 2>/dev/null)\" ]"
check "SSH のホスト鍵がこの起動で作られた" \
	bash -c "[ \"\$(stat -c %Y /etc/ssh/ssh_host_ed25519_key)\" -ge $(boot_epoch) ]"
check "IPv4 の既定経路がある ($(primary_ipv4))" test -n "$(primary_ipv4)"
check "DNS が引ける (deb.debian.org)" getent ahostsv4 deb.debian.org
check "systemd の順序の循環が無い" bash -c '! journalctl -b | grep -q "ordering cycle"'

check_done
