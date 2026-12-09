#!/bin/sh
# 一次装好 dl.runnercoach.cn 的 Let's Encrypt 证书，并把它推到阿里云 CDN。
#
#     sudo bash /opt/runnercoach/tools/setup_acme.sh
#
# 前提：/etc/runnercoach/acme.env 里的 Ali_Key / Ali_Secret 已填（RAM 子账号，
# 权限只需要「云解析记录读写」+「CDN 证书设置」）。
#
# 跑完之后：acme.sh 每天自己检查（cron 见 /etc/cron.d/runnercoach-acme），
# 到期前 30 天自动续，续完自动调 cdn_cert.py upload 推到 CDN —— 不用再管。
set -e

ENVF=/etc/runnercoach/acme.env
ACME=/root/.acme.sh/acme.sh

[ -f "$ENVF" ] || { echo "× 缺少 $ENVF"; exit 2; }
# shellcheck disable=SC1090
set -a; . "$ENVF"; set +a

if [ -z "$Ali_Key" ] || [ -z "$Ali_Secret" ]; then
    echo "× $ENVF 里 Ali_Key / Ali_Secret 还是空的"
    echo "  去阿里云 RAM 建个子账号（只授权 cdn 证书 + alidns 记录），把 AK 填进去"
    exit 2
fi

DOM="${CDN_DOMAIN:-dl.runnercoach.cn}"
CRT="${CERT_FILE:-/etc/runnercoach/cert/$DOM.crt}"
KEY="${KEY_FILE:-/etc/runnercoach/cert/$DOM.key}"

echo "→ 签发 $DOM（DNS-01，经阿里云云解析自动加 TXT）"
# 明确指定 Let's Encrypt：acme.sh v3 默认走 ZeroSSL，会多一步邮箱注册，
# 而且不同 CA 的续期节奏不一样，这里固定下来省得以后排查。
"$ACME" --issue --dns dns_ali -d "$DOM" --keylength 2048 \
         --server letsencrypt --force

echo "→ 安装证书到 $CRT / $KEY，并挂上「续期后自动推 CDN」"
"$ACME" --install-cert -d "$DOM" \
    --key-file "$KEY" \
    --fullchain-file "$CRT" \
    --reloadcmd "set -a; . $ENVF; set +a; /usr/bin/python3 /opt/runnercoach/tools/cdn_cert.py upload"

echo "→ 先推一次到 CDN（不等 90 天）"
set -a; . "$ENVF"; set +a
/usr/bin/python3 /opt/runnercoach/tools/cdn_cert.py upload

echo
echo "完成。以后每天 03:17 自动检查续期，续完自动更新 CDN 证书。"
echo "手动看一眼：sudo python3 /opt/runnercoach/tools/cdn_cert.py status"
