#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  SUDO="sudo"
else
  SUDO=""
fi

if [[ ! -f /etc/os-release ]]; then
  echo "Cannot detect OS (missing /etc/os-release)."
  exit 1
fi

# shellcheck disable=SC1091
source /etc/os-release
ID_LIKE_LOWER="${ID_LIKE:-}"
ID_LOWER="${ID:-}"

is_apt() {
  [[ "$ID_LOWER" == "ubuntu" || "$ID_LOWER" == "debian" || "$ID_LIKE_LOWER" == *"debian"* ]]
}

is_rpm() {
  [[ "$ID_LOWER" == "rhel" || "$ID_LOWER" == "centos" || "$ID_LOWER" == "rocky" || "$ID_LOWER" == "almalinux" || "$ID_LOWER" == "fedora" || "$ID_LIKE_LOWER" == *"rhel"* || "$ID_LIKE_LOWER" == *"fedora"* ]]
}

is_suse() {
  [[ "$ID_LOWER" == "opensuse" || "$ID_LOWER" == "sles" || "$ID_LIKE_LOWER" == *"suse"* ]]
}

ensure_cmd() {
  local cmd="$1"
  local pkg="$2"
  if ! command -v "$cmd" >/dev/null 2>&1; then
    if is_apt; then
      $SUDO apt-get update -y
      $SUDO apt-get install -y "$pkg"
    elif is_rpm && command -v dnf >/dev/null 2>&1; then
      $SUDO dnf install -y "$pkg"
    elif is_rpm; then
      $SUDO yum install -y "$pkg"
    elif is_suse; then
      $SUDO zypper --non-interactive install "$pkg"
    else
      echo "Unsupported distro for installing $pkg"
      exit 1
    fi
  fi
}

echo "[1/5] Installing prerequisites..."
ensure_cmd curl curl
ensure_cmd ca-certificates ca-certificates
ensure_cmd gpg gnupg

if ! command -v docker >/dev/null 2>&1; then
  echo "[2/5] Installing Docker Engine..."
  curl -fsSL https://get.docker.com | $SUDO sh
else
  echo "[2/5] Docker already installed."
fi

if command -v systemctl >/dev/null 2>&1; then
  $SUDO systemctl enable --now docker
fi

echo "[3/5] Installing NVIDIA Container Toolkit..."
if is_apt; then
  $SUDO mkdir -p /usr/share/keyrings
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | \
    $SUDO gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
    $SUDO tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null
  $SUDO apt-get update -y
  $SUDO apt-get install -y nvidia-container-toolkit
elif is_rpm; then
  if command -v dnf >/dev/null 2>&1; then
    $SUDO dnf config-manager --add-repo https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo
    $SUDO dnf install -y nvidia-container-toolkit
  else
    $SUDO yum-config-manager --add-repo https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo
    $SUDO yum install -y nvidia-container-toolkit
  fi
elif is_suse; then
  $SUDO zypper ar -f https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo
  $SUDO zypper --non-interactive install nvidia-container-toolkit
else
  echo "Unsupported distro for NVIDIA Container Toolkit install."
  exit 1
fi

echo "[4/5] Configuring Docker runtime for NVIDIA..."
$SUDO nvidia-ctk runtime configure --runtime=docker
if command -v systemctl >/dev/null 2>&1; then
  $SUDO systemctl restart docker
fi

echo "[5/5] Verifying NVIDIA driver..."
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi || true
else
  echo "nvidia-smi not found. Please install NVIDIA driver and reboot, then re-run this script."
  exit 2
fi

echo "Done. Docker GPU runtime should be ready."
