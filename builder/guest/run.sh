#!/bin/bash
# ビルド / 確認の VM の中で動く (builder/build.py が cloud-init の runcmd で起動する)。
#
#   run.sh build|verify <スクリプト>...
#
# スクリプトを順に流し、結果を WITENP-BUILD-OK / WITENP-BUILD-FAIL (確認では
# WITENP-VERIFY-*) の 1 行でコンソールに返して VM を止める。結果の行は /dev/kmsg 経由で
# 出す (/dev/ttyS0 へ直接書くと、getty と重なって書けないことがある)。スクリプト自体の
# 出力は cloud-init がコンソールに出す。
set -uo pipefail

phase=$1
shift
marker="WITENP-${phase^^}"
state=/var/lib/witenp-image

finish() {
	echo "$1" >/dev/kmsg
	systemctl poweroff
	exit 0
}

if [ "$phase" = build ]; then
	mkdir -p "$state"
	# 確認の起動で、machine-id が作り直されたことを比べるため
	cp /etc/machine-id "$state/build-machine-id"
fi

for script in "$@"; do
	echo "=== $phase: $script"
	bash "$script"
	rc=$?
	if [ "$rc" -ne 0 ]; then
		finish "$marker-FAIL $(basename "$script") exited with $rc"
	fi
done

if [ "$phase" = build ]; then
	# 配布物に付けるパッケージ一覧 (<イメージ>.manifest)
	if command -v dpkg-query >/dev/null; then
		dpkg-query -W -f '${Package}\t${Version}\n' | sort >"$state/manifest"
	elif command -v rpm >/dev/null; then
		rpm -qa --qf '%{NAME}\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort >"$state/manifest"
	fi
	# レシピが主なバージョンを key=value で書く (無ければ空)
	touch "$state/versions"
	fstrim -av || true
fi

finish "$marker-OK"
