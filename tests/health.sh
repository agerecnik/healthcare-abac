#!/bin/sh
set -eu
server=$1
shift
# Compose keeps dependencies running between one-off runners. A new suite
# needs fresh tmpfs data even if the previous runner was interrupted.
if [ -f /faults/run ]; then
    read -r run < /faults/run
    if [ -f /data/run ]; then
        read -r previous < /data/run
        if [ "$previous" != "$run" ]; then
            kill -TERM 1
            exit 1
        fi
    fi
    "$@"
    echo "$run" > /data/run
    echo "$run" > "/faults/$server"
else
    exec "$@"
fi
