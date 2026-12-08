#!/usr/bin/env bash
# Example server deployment: the first install and every update. Set the values below, or pass them in the
# environment: HOST=root@server KEY=~/.ssh/key STRINGS=/path/strings.json examples/deploy-bot.sh
# One SSH control connection is reused for every transfer and remote command.
# An update keeps the bot's state, so the owner stays paired and the groups stay listed; the previous unit file is
# kept next to the new one as <name>.service.previous.
set -Eeuo pipefail

HOST="${HOST:-root@example.invalid}"
KEY="${KEY:-$HOME/.ssh/example}"
NAME="${NAME:-tg-tool-bot}"
TOKEN_FILE="${TOKEN_FILE:-$HOME/.config/tg-tool/bot/token}"
CERT="${CERT:-$HOME/.config/tg-tool/bot/owner.crt}"
STRINGS="${STRINGS:-/absolute/path/to/private/storage/strings.json}"
RUSER="${NAME//-/}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CONTROL="/tmp/tg-tool-deploy-%C"   # %C: a hash of the host, port and user
SSH=(ssh -o BatchMode=yes -o ControlMaster=auto -o ControlPath="$CONTROL" -o ControlPersist=60 -i "$KEY" "$HOST")
SCP=(scp -q -o BatchMode=yes -o ControlMaster=auto -o ControlPath="$CONTROL" -i "$KEY")

[[ "$HOST" != *example.invalid ]] || { echo "set HOST (and KEY, STRINGS) first" >&2; exit 2; }
for file in "$KEY" "$TOKEN_FILE" "$CERT" "$STRINGS"; do
  [ -s "$file" ] || { echo "missing: $file" >&2; exit 2; }
done
[[ "$NAME" =~ ^[a-z][a-z0-9-]{1,40}$ ]] || { echo "invalid NAME: $NAME" >&2; exit 2; }

"${SSH[@]}" true
trap 'ssh -O exit -o ControlPath="$CONTROL" "$HOST" >/dev/null 2>&1 || true' EXIT

"${SSH[@]}" NAME="$NAME" RUSER="$RUSER" bash -s <<'REMOTE'
set -Eeuo pipefail
id "$RUSER" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$RUSER"
install -d -m 755 -o root -g root "/opt/$NAME"
install -d -m 755 -o root -g root "/opt/$NAME/src"
install -d -m 750 -o root -g "$RUSER" "/etc/$NAME"
install -d -m 700 -o "$RUSER" -g "$RUSER" "/var/lib/$NAME/inbox" "/var/lib/$NAME/outbox"
REMOTE

"${SCP[@]}" "$CERT" "$HOST:/etc/$NAME/owner.crt"
"${SSH[@]}" "chown root:$RUSER /etc/$NAME/owner.crt && chmod 640 /etc/$NAME/owner.crt"   # a running bot keeps reading it
"${SCP[@]}" "$STRINGS" "$HOST:/opt/$NAME/strings.json"
"${SCP[@]}" -r "$HERE/tg_tool" "$HERE/setup.py" "$HERE/README.md" "$HOST:/opt/$NAME/src/"
# Build first: if the install fails, the running service and its unit are still the old ones.
"${SSH[@]}" NAME="$NAME" bash -s <<'REMOTE'
set -Eeuo pipefail
python3 -m venv "/opt/$NAME/venv"
# The bot needs no dependencies; --force-reinstall replaces the same version on an update.
"/opt/$NAME/venv/bin/pip" install --disable-pip-version-check --no-deps --force-reinstall "/opt/$NAME/src"
"/opt/$NAME/venv/bin/tg-tool" bot-server --help >/dev/null
REMOTE
"${SSH[@]}" "[ ! -f /etc/systemd/system/$NAME.service ] || cp -p /etc/systemd/system/$NAME.service /etc/systemd/system/$NAME.service.previous"
sed -e "s/@NAME@/$NAME/g" -e "s/@USER@/$RUSER/g" "$HERE/schedulers/tg-tool-bot.service" \
  | "${SSH[@]}" "cat > /etc/systemd/system/$NAME.service"
"${SSH[@]}" "umask 077; printf 'TOKEN=%s\n' \"\$(cat)\" > /etc/$NAME/env" < <(tr -d '\r\n ' < "$TOKEN_FILE")
"${SSH[@]}" NAME="$NAME" bash -s <<'REMOTE'
set -Eeuo pipefail
systemctl daemon-reload
systemctl enable "$NAME"
systemctl restart "$NAME"          # enable --now would leave a running service on the old code
sleep 3
systemctl is-active "$NAME"
REMOTE

"${SSH[@]}" "journalctl -u $NAME -n 20 --no-pager -o cat | grep -A2 -- '/pair ' || true"
echo "Deployed. If the bot has no owner yet, send it the /pair line above now: the code stays in the server's"
echo "journal until it is used, and whoever sends it first becomes the owner."
