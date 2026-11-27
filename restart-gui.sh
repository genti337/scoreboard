#!/bin/sh
set -e

sudo systemctl restart scoreboard-controller.service
exec systemctl is-active scoreboard-controller.service
