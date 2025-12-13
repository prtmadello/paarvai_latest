#!/bin/bash

echo "Restarting network services..."

# Network reset
/usr/sbin/ip route del default 2>/dev/null
/usr/sbin/ip route add default via 192.168.31.1 dev enp3s0
/bin/systemctl restart systemd-resolved
/bin/systemctl restart NetworkManager

# GUI apps (will run only if GUI session exists)
flatpak run com.microsoft.Teams &
/usr/bin/anydesk &

