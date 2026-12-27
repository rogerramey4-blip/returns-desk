#!/usr/bin/env bash
# Sets up both Sprites from this folder, using your `fly auth login`. Works in Git Bash, macOS and Linux.
#   bash deploy/up.sh room      the fitting room, with a timed reset test
#   bash deploy/up.sh update    send changed code to the counter
#   bash deploy/up.sh worker    send a changed room/worker.py and make a new clean checkpoint
#   bash deploy/up.sh counter   the public counter (add connectors first; MODEL_NAME=... is optional)
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 FLY_NO_PROMPT=1   # keep Git Bash from rewriting /paths
FLY=$(command -v fly || echo "$HOME/.fly/bin/fly")
ORG=${ORG:-personal} ROOM=fitting-room DESK=returns-counter LIMIT=${LIMIT:-2}
PY=$(command -v python3 >/dev/null 2>&1 && python3 -c 1 2>/dev/null && echo python3 || echo python)
on() { local s=$1; shift; "$FLY" sprites exec -o "$ORG" -s "$s" --no-port-forward -- bash -lc "$*"; }
api() { "$FLY" sprites api -o "$ORG" "$@" -H "Sprites-Api-Version: 2026-12-01"; }

make_sprite() {
  "$FLY" sprites create -o "$ORG" "$1" --label "$1" --idle-timeout 1m --skip-console
  "$FLY" sprites spend-limit set -o "$ORG" "$1" "$LIMIT"
}

wait_ready() { for _ in $(seq 60); do on $ROOM "curl -sf localhost:8090/health" 2>/dev/null && return; sleep 1; done; echo "The fitting room is not answering."; return 1; }

room() {
  echo "1. The Sprite, limited to \$$LIMIT a month"; make_sprite $ROOM
  echo "2. LibreOffice and one Python file"
  on $ROOM "sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends libreoffice-calc python3-uno fonts-liberation >/dev/null && df -h / | tail -1"
  "$FLY" sprites file push -o "$ORG" -s $ROOM -p room/worker.py /home/sprite/room/worker.py
  "$FLY" sprites services register -o "$ORG" $ROOM fitting --port 8090 --cwd /home/sprite/room \
    -e ROOM_HOST=0.0.0.0 -- /usr/bin/python3 worker.py
  wait_ready; echo
  echo "3. Cut it off from the internet"
  echo '{"rules":[{"domain":"*","action":"deny"}]}' | "$FLY" sprites network-policy set -o "$ORG" $ROOM --yes --file -
  wait_ready; echo
  on $ROOM "if curl -sS -m 5 https://example.org >/dev/null 2>&1; then echo 'STILL ONLINE'; exit 1; else echo ' no way out: good'; fi"
  echo "4. The clean checkpoint"
  api -s $ROOM /checkpoint -X POST -H "Content-Type: application/json" -d '{"id":"clean","comment":"before any customer"}'; echo
  echo "5. Does a reset really wipe it, and how long does it take?"
  on $ROOM "touch ~/left-behind"; local t=$SECONDS
  "$FLY" sprites restore -o "$ORG" -s $ROOM --yes clean
  wait_ready; echo " back after about $((SECONDS - t))s"
  on $ROOM "if [ -e ~/left-behind ]; then echo 'NOT WIPED'; exit 1; else echo 'wiped: good'; fi"
}

worker() {
  local was new; was=$(on $DESK '. ~/desk.env; printf %s "$ROOM_CHECKPOINT"'); new="clean-$(date +%m%d%H%M%S)"
  wait_ready; echo   # a sleeping Sprite cannot be restored
  "$FLY" sprites restore -o "$ORG" -s $ROOM --yes "$was"; wait_ready; echo
  "$FLY" sprites file push -o "$ORG" -s $ROOM room/worker.py /home/sprite/room/worker.py
  "$FLY" sprites services restart -o "$ORG" $ROOM fitting; wait_ready; echo
  on $ROOM "if curl -sS -m 5 https://example.org >/dev/null 2>&1; then echo 'STILL ONLINE'; exit 1; else echo 'no way out: good'; fi"
  api -s $ROOM /checkpoint -X POST -H "Content-Type: application/json" -d "{\"id\":\"$new\",\"comment\":\"before any customer\"}"; echo
  on $DESK "sed -i 's/ROOM_CHECKPOINT=[^ ]*/ROOM_CHECKPOINT=$new/' ~/desk.env; grep -o 'ROOM_CHECKPOINT=.*' ~/desk.env"
}

# A restore also puts back services and automations, so the API wants those two actions as well.
reset_token() {
  api /v1/tokens -X POST -H "Content-Type: application/json" \
    -d "{\"description\":\"desk: reset fitting room\",\"ttl\":2592000,\"sprites\":{\"$ROOM\":[\"restore\",\"services\",\"automations\"]}}" |
    "$PY" -c 'import json,sys;sys.stdout.write(json.load(sys.stdin)["token"])' |
    "$FLY" sprites exec -o "$ORG" -s $DESK --no-port-forward --stdin -- bash -c 'umask 077; cat > ~/reset.token'
}

send_code() {
  tar -cz --exclude=__pycache__ counter samples | "$FLY" sprites exec -o "$ORG" -s $DESK --no-port-forward --stdin -- \
    bash -c 'rm -rf ~/desk && mkdir ~/desk && tar -xz --no-same-owner -C ~/desk'
}

counter() {
  echo "1. The Sprite, limited to \$$LIMIT a month"; make_sprite $DESK
  send_code
  echo "2. Let it reach the fitting room"
  "$FLY" sprites grants create -o "$ORG" desk-to-room --source $DESK --target $ROOM/fitting
  echo "3. A 30-day token that can reset the fitting room"
  reset_token
  echo "4. Open the counter, and check the Box inbox at 3:00 every night"
  on $DESK "cat > ~/desk.env <<EOF
export HOST=0.0.0.0 PORT=8080 DESK_DATA=\$HOME/desk-data RESET_TOKEN_FILE=\$HOME/reset.token
export ROOM_URL=http://fitting--$ROOM.sprite.internal ROOM_SPRITE=$ROOM ROOM_CHECKPOINT=clean
export MODEL_NAME='${MODEL_NAME:-}'
EOF"
  "$FLY" sprites services register -o "$ORG" $DESK http --port 8080 -- \
    bash -lc '. ~/desk.env && cd ~/desk && exec python3 -m counter.app'
  "$FLY" sprites automations create -o "$ORG" $DESK box-inbox --cron '0 3 * * *' --timezone America/New_York \
    --exec --after sleep_if_woken --timeout 30m -- bash -lc '. ~/desk.env && cd ~/desk && python3 -m counter.inbox'
  "$FLY" sprites url -o "$ORG" $DESK
  echo "Private for now. To open it to everyone: fly sprites config update -o $ORG $DESK --url-auth public"
}

case "${1:-}" in room) room ;; worker) worker ;; counter) counter ;;
  token) reset_token; "$FLY" sprites services restart -o "$ORG" $DESK http ;;
  update) send_code; "$FLY" sprites services restart -o "$ORG" $DESK http ;; *) echo "usage: bash deploy/up.sh room|worker|counter|update|token"; exit 2 ;; esac
