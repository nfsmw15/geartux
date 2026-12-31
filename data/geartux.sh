#!/bin/sh
PYTHONPATH="/usr/share/geartux${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPATH
exec /usr/bin/python3 -m geartux "$@"
