#!/bin/bash
# Open (or re-attach to) a tmux session that works like the GUI, over SSH:
#
#   +--------------------------------------------+
#   |  app_cli.py dashboard  (live monitor)      |
#   +----------------------+---------------------+
#   |  shell: change       |  service logs       |
#   |  settings here       |  (journalctl -f)    |
#   +----------------------+---------------------+
#
# Usage:  ./tmux_dashboard.sh [session-name]      (default session name: freenove)
# Detach: Ctrl+b then d      Re-attach: run this script again
# Close:  tmux kill-session -t freenove

SESSION="${1:-freenove}"
DIR="$(cd "$(dirname "$0")" && pwd)"

if ! command -v tmux >/dev/null 2>&1; then
    echo "tmux is not installed. Install it with: sudo apt install -y tmux"
    exit 1
fi

if ! tmux has-session -t "$SESSION" 2>/dev/null; then
    # Top: dashboard. Pressing q drops to a shell instead of closing the pane.
    TOP=$(tmux new-session -d -P -F '#{pane_id}' -s "$SESSION" -n freenove -c "$DIR" \
        "python3 '$DIR/app_cli.py' dashboard; echo; echo 'Dashboard closed. Restart: python3 app_cli.py dashboard'; exec bash")

    # Bottom-left: shell for configuration commands
    SHELL_PANE=$(tmux split-window -v -l 40% -P -F '#{pane_id}' -t "$TOP" -c "$DIR")
    tmux send-keys -t "$SHELL_PANE" "clear; python3 app_cli.py help" Enter

    # Bottom-right: live logs of the background services
    tmux split-window -h -l 50% -t "$SHELL_PANE" -c "$DIR" \
        "journalctl -f -n 20 -u task_led -u task_fan -u task_oled; exec bash"

    tmux select-pane -t "$SHELL_PANE"
    tmux set-option -t "$SESSION" mouse on >/dev/null
fi

if [ -n "$TMUX" ]; then
    tmux switch-client -t "$SESSION"
else
    tmux attach-session -t "$SESSION"
fi
