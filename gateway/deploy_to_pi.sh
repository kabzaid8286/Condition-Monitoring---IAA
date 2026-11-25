#!/usr/bin/env bash
# Script to synchronize updated gateway files to Raspberry Pi 5
PI_HOST="${1:-10.42.0.1}"
PI_USER="admin"

echo "📡 Syncing updated gateway files to Raspberry Pi 5 at ${PI_HOST}..."

# Transfer gateway script and updated systemd service
scp gateway/rpi_publisher.py ${PI_USER}@${PI_HOST}:/home/admin/gateway/rpi_publisher.py
scp gateway/condition-monitor-gateway.service ${PI_USER}@${PI_HOST}:/home/admin/gateway/condition-monitor-gateway.service

# Reload systemd and restart service on Pi
ssh ${PI_USER}@${PI_HOST} "sudo cp /home/admin/gateway/condition-monitor-gateway.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl restart condition-monitor-gateway.service"

echo "✅ Gateway service updated and restarted on Raspberry Pi 5!"
