#!/bin/bash
# chaos_test.sh: Simulate a graceful outage of local Nginx to trigger DR failover
# Usage: bash chaos_test.sh

set -e

# Stop Nginx container safely

echo "[chaos_test] Stopping local Nginx and Prometheus containers..."
echo "[chaos_test] Stopping local Nginx container..."
docker compose stop nginx

echo "[chaos_test] Nginx stopped. DR failover should trigger if monitoring is active."
