#!/bin/sh
# Install static docker client for probe execution inside containers.
set -e
ARCH=$(uname -m)
case "$ARCH" in
  x86_64|amd64) ARCH=amd64 ;;
  aarch64|arm64) ARCH=aarch64 ;;
  *) echo "skip docker cli for $ARCH"; exit 0 ;;
esac
curl -fsSL "https://download.docker.com/linux/static/stable/${ARCH}/docker-27.3.1.tgz" -o /tmp/docker.tgz
tar -xzf /tmp/docker.tgz -C /tmp
mv /tmp/docker/docker /usr/local/bin/docker
chmod +x /usr/local/bin/docker
rm -rf /tmp/docker /tmp/docker.tgz
