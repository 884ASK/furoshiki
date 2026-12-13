#!/bin/bash
# Double-click on a Mac: Terminal opens and starts furoshiki (the same as ./furoshiki-local).
cd "$(dirname "$0")" && exec ./furoshiki-local
