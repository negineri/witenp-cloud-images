# 確認のスクリプト用の関数 (source して使う)。確認の VM の中で動く。
#
#   . /root/witenp/lib.sh
#   check "pveproxy が動いている" systemctl is-active --quiet pveproxy
#   ...
#   check_done   # 失敗したものがあれば非 0 を返す
#
# check は "verify ok: <名前>" / "verify NG: <名前>" を出す。ビルドごとに公開する
# コンソールのログで、何を確かめたかが分かる。

WITENP_ERRORS=()

check() {
	local name=$1
	shift
	if "$@" >/dev/null 2>&1; then
		echo "verify ok: $name"
	else
		echo "verify NG: $name"
		WITENP_ERRORS+=("$name")
	fi
}

check_done() {
	if [ "${#WITENP_ERRORS[@]}" -ne 0 ]; then
		echo "verify failed: ${WITENP_ERRORS[*]}"
		return 1
	fi
	return 0
}

# この起動の開始時刻 (エポック秒)
boot_epoch() {
	date -d "$(uptime -s)" +%s
}

# 既定経路の送信元の IPv4 アドレス
primary_ipv4() {
	ip -4 -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p'
}
