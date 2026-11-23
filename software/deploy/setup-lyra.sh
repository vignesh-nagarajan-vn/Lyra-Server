#!/usr/bin/env bash
# Set up Lyra on Ubuntu Server 24.04. Run from a checkout of this repo:
#   sudo software/deploy/setup-lyra.sh            # every step, in order
#   sudo software/deploy/setup-lyra.sh llama gen  # only some steps
#   sudo software/deploy/setup-lyra.sh gen services  # after adding or removing a GPU
# Steps are safe to re-run. Nothing here opens router ports; Funnel stays off.
set -euo pipefail

SW="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # the repo's software/ folder
LLAMA_CPP_REF="${LLAMA_CPP_REF:-master}"   # pin a tag once the go/no-go build is known good
ETC=/etc/lyra
OPT=/opt/lyra
STEPS_ALL=(packages swap watchdog user dirs llama lyrad config hwaccess docker sandbox gen services tailscale check)

log() { printf '\n== %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
as_lyra() { sudo -u lyra -H env XDG_RUNTIME_DIR="/run/user/$(id -u lyra)" "$@"; }

[[ $EUID -eq 0 ]] || die "run with sudo"
grep -q 'VERSION_ID="24.04"' /etc/os-release || echo "warning: tested on Ubuntu 24.04 only"

step_packages() {
  log "packages"
  apt-get update
  apt-get install -y git build-essential cmake ninja-build pkg-config curl ca-certificates \
    libvulkan-dev glslc mesa-vulkan-drivers vulkan-tools python3 python3-venv \
    lm-sensors uidmap dbus-user-session openssl jq
  if ! command -v docker >/dev/null; then
    # Docker's own repo: Ubuntu's docker.io lacks the rootless extras the sandbox needs.
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin \
      docker-ce-rootless-extras
  fi
}

step_swap() {
  log "swap"
  # A safety net for RAM spikes (8 GB is tight): services slow down instead of being killed.
  # The sandbox never swaps (--memory-swap equals --memory). Low swappiness keeps the model
  # servers and services in RAM until memory actually runs short.
  local have_kib want_kib=$((4 * 1024 * 1024))
  have_kib=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
  if (( have_kib >= want_kib )); then
    echo "swap already $((have_kib / 1024)) MiB"
  elif [[ ! -f /swapfile ]]; then
    fallocate -l "$((want_kib - have_kib))K" /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  echo 'vm.swappiness = 10' > /etc/sysctl.d/99-lyra-swap.conf
  sysctl -q -p /etc/sysctl.d/99-lyra-swap.conf
  swapon --show
}

step_watchdog() {
  log "hardware watchdog"
  # systemd pets a hardware timer every 30 s. If the kernel or systemd freezes, the timer runs
  # out and the board resets itself: Lyra recovers with nobody there (winter break). It does
  # not catch a GPU hang that leaves Linux running. Ubuntu blacklists watchdog drivers from
  # loading on their own; loading one by name still works. Z270: the chipset's iTCO timer,
  # else the Nuvoton Super I/O's.
  local m mod=""
  if [[ ! -e /dev/watchdog0 ]]; then
    for m in iTCO_wdt w83627hf_wdt; do
      if modprobe "$m" 2>/dev/null && [[ -e /dev/watchdog0 ]]; then mod=$m; break; fi
      modprobe -r "$m" 2>/dev/null || true
    done
    if [[ -z $mod ]]; then
      echo "warning: no hardware watchdog found (check the BIOS); Lyra will not reboot on a freeze"
      return 0
    fi
    echo "$mod" > /etc/modules-load.d/lyra-watchdog.conf
  fi
  install -d /etc/systemd/system.conf.d
  cat > /etc/systemd/system.conf.d/lyra-watchdog.conf <<'CONF'
[Manager]
RuntimeWatchdogSec=60s
RebootWatchdogSec=5min
CONF
  systemctl daemon-reexec
  echo "watchdog: $(cat /sys/class/watchdog/watchdog0/identity 2>/dev/null || echo unknown)," \
    "$(systemctl show -p RuntimeWatchdogUSec --value)"
}

step_user() {
  log "lyra user"
  id lyra >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash lyra
  usermod -aG render,video lyra             # Vulkan access to the GPUs
  grep -q '^lyra:' /etc/subuid || usermod --add-subuids 200000-265535 lyra
  grep -q '^lyra:' /etc/subgid || usermod --add-subgids 200000-265535 lyra
  loginctl enable-linger lyra               # keeps rootless Docker running without a login
}

step_dirs() {
  log "directories"
  install -d -o lyra -g lyra -m 0750 /var/lib/lyra /var/lib/lyra/scratch
  install -d -o lyra -g lyra -m 0755 /srv/lyra /srv/lyra/models /srv/lyra/datasets \
    /srv/lyra/notes
  install -d -m 0755 "$ETC" "$ETC/generated" "$OPT"
}

step_llama() {
  log "llama.cpp ($LLAMA_CPP_REF, Vulkan)"
  if [[ ! -d /opt/llama.cpp/.git ]]; then
    git clone https://github.com/ggml-org/llama.cpp /opt/llama.cpp
  fi
  git -C /opt/llama.cpp fetch --tags origin
  git -C /opt/llama.cpp checkout -q "$LLAMA_CPP_REF"
  [[ "$LLAMA_CPP_REF" == master ]] && git -C /opt/llama.cpp pull -q --ff-only origin master
  cmake -S /opt/llama.cpp -B /opt/llama.cpp/build -G Ninja -DGGML_VULKAN=ON \
    -DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=OFF
  cmake --build /opt/llama.cpp/build -j "$(nproc)"
  echo "built llama.cpp $(git -C /opt/llama.cpp rev-parse --short HEAD)"
  /opt/llama.cpp/build/bin/llama-server --list-devices || true
}

step_lyrad() {
  log "lyrad"
  rm -rf "$OPT/src" && mkdir -p "$OPT/src"
  cp -r "$SW/lyrad" "$OPT/src/lyrad"
  python3 -m venv "$OPT/lyrad/.venv"
  "$OPT/lyrad/.venv/bin/pip" install -q --upgrade pip
  "$OPT/lyrad/.venv/bin/pip" install -q "$OPT/src/lyrad"
  ln -sf "$OPT/lyrad/.venv/bin/lyrad" /usr/local/bin/lyrad
}

step_config() {
  log "config and secrets"
  [[ -f "$ETC/lyra.toml" ]] || cp "$SW/lyrad/lyra.example.toml" "$ETC/lyra.toml"
  if [[ ! -f "$ETC/lyra.env" ]]; then
    install -m 0600 -o lyra -g lyra "$SW/lyrad/.env.example" "$ETC/lyra.env"
  fi
  local env="$ETC/lyra.env" pg
  set_if_empty() {  # name value
    if grep -q "^$1=$" "$env"; then sed -i "s|^$1=$|$1=$2|" "$env"; fi
  }
  set_if_empty LITELLM_MASTER_KEY "sk-$(openssl rand -hex 24)"
  set_if_empty WEBUI_SECRET_KEY "$(openssl rand -hex 32)"
  set_if_empty POSTGRES_PASSWORD "$(openssl rand -hex 24)"
  pg="$(grep '^POSTGRES_PASSWORD=' "$env" | cut -d= -f2-)"
  sed -i "s|^DATABASE_URL=.*|DATABASE_URL=postgresql://litellm:${pg}@127.0.0.1:5432/litellm|" "$env"
  sed -i "s|^DOCKER_HOST=.*|DOCKER_HOST=unix:///run/user/$(id -u lyra)/docker.sock|" "$env"
  chown lyra:lyra "$env" && chmod 0600 "$env"
  lyrad --config "$ETC/lyra.toml" check
}

step_hwaccess() {
  log "power cap and fan access for the lyra user"
  # nct6775 covers the Nuvoton Super I/O on MSI boards (Z270 Gaming M5).
  # Check `sensors` afterwards and set [fans] hwmon_name to the chip it shows.
  echo nct6775 > /etc/modules-load.d/lyra.conf
  modprobe nct6775 2>/dev/null || echo "nct6775 did not load; set [fans] enabled = false for now"
  cat > /etc/udev/rules.d/90-lyra.rules <<'RULES'
# Let lyrad (user lyra) set GPU power caps and drive the duct fans.
SUBSYSTEM=="hwmon", ATTR{name}=="amdgpu", RUN+="/bin/sh -c 'chgrp lyra /sys%p/power1_cap && chmod g+w /sys%p/power1_cap'"
SUBSYSTEM=="hwmon", ATTR{name}=="nct67*", RUN+="/bin/sh -c 'cd /sys%p && chgrp lyra pwm[0-9] pwm[0-9]_enable && chmod g+w pwm[0-9] pwm[0-9]_enable'"
RULES
  udevadm control --reload
  udevadm trigger --subsystem-match=hwmon
}

step_docker() {
  log "rootless Docker for the sandbox"
  systemctl enable --now docker   # rootful daemon: LiteLLM, Postgres, Open WebUI only
  systemctl start "user@$(id -u lyra).service"
  if ! as_lyra docker --host "unix:///run/user/$(id -u lyra)/docker.sock" info >/dev/null 2>&1
  then
    as_lyra dockerd-rootless-setuptool.sh install
  fi
}

step_sandbox() {
  log "sandbox image"
  as_lyra env DOCKER_HOST="unix:///run/user/$(id -u lyra)/docker.sock" \
    docker build -t lyra-sandbox:latest "$SW/deploy/sandbox"
}

step_gen() {
  log "generate service configs ($(gpu_mode_hint))"
  # [gpus] mode = auto picks sgpu with one card, dgpu with two. Rerun gen + services after
  # adding or removing a card.
  lyrad --config "$ETC/lyra.toml" gen --out "$ETC/generated"
  echo "gpu mode: $(cat "$ETC/generated/gpu-mode")"
  cp "$ETC"/generated/*.service /etc/systemd/system/
  cp "$SW/deploy/compose.yaml" "$ETC/compose.yaml"
  systemctl daemon-reload
}

# llama-server units for the current GPU mode, written by `lyrad gen`.
llama_units() {
  [[ -f "$ETC/generated/llama-units" ]] || die "no generated configs: run the gen step first"
  tr '\n' ' ' < "$ETC/generated/llama-units"
}

gpu_mode_hint() {
  local n
  n=$( (grep -lx amdgpu /sys/class/hwmon/*/name 2>/dev/null || true) | wc -l)
  echo "$n amdgpu card(s) found"
}

missing_models() {
  "$OPT/lyrad/.venv/bin/python" - "$ETC/lyra.toml" <<'PY'
import sys
from pathlib import Path
from lyrad.config import load_config
cfg = load_config(sys.argv[1], sysfs="/sys")
for s in cfg.model_servers.values():
    p = Path(cfg.paths.models_dir) / s.model_file
    if not p.exists():
        print(p)
PY
}

step_services() {
  log "services"
  llama_units >/dev/null   # stops here if gen has not run
  docker compose --env-file "$ETC/lyra.env" -f "$ETC/compose.yaml" up -d
  local missing
  missing="$(missing_models)"
  if [[ -n "$missing" ]]; then
    echo "model files missing, llama-server units not started:"
    echo "$missing"
    echo "copy them into /srv/lyra/models, then: sudo systemctl enable --now $(llama_units)"
  else
    # shellcheck disable=SC2046
    systemctl enable --now $(llama_units)
  fi
  # sgpu: no bulk server. Stop a llama-gpu1 left over from a two-card setup.
  if ! grep -qx llama-gpu1 "$ETC/generated/llama-units"; then
    systemctl disable --now llama-gpu1 2>/dev/null || true
    rm -f /etc/systemd/system/llama-gpu1.service
    systemctl daemon-reload
  fi
  systemctl enable --now lyrad
}

step_tailscale() {
  log "Tailscale"
  command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
  tailscale status >/dev/null 2>&1 || tailscale up --hostname lyra
  # Publish the front doors on the tailnet only. Funnel stays off until TAMU rules are checked.
  tailscale serve --bg --http=8090 http://127.0.0.1:8090
  tailscale serve --bg --http=4000 http://127.0.0.1:4000
  tailscale serve --bg --http=3000 http://127.0.0.1:3000
  tailscale serve status
}

step_check() {
  log "check"
  # shellcheck disable=SC2046
  systemctl --no-pager --lines=0 status lyrad $(llama_units) || true
  curl -fsS http://127.0.0.1:8090/healthz && echo
  cat <<'NEXT'

Next:
  1. Make keys (class owner, friends or background), e.g.:
       sudo lyrad --config /etc/lyra/lyra.toml key create vignesh --class owner
       sudo lyrad --config /etc/lyra/lyra.toml key create workflows --class background
       sudo lyrad --config /etc/lyra/lyra.toml key create openwebui --class friends --rpm 30
     Put the background key in LYRA_BACKGROUND_KEY and Open WebUI's in OPENWEBUI_LITELLM_KEY
     in /etc/lyra/lyra.env, then: sudo software/deploy/setup-lyra.sh services
  2. Check `/opt/llama.cpp/build/bin/llama-server --list-devices`: the MI25 must be the
     device in [gpu0] (and [gpu1] with two cards), not the CPU's Intel graphics. Fix the
     device names in /etc/lyra/lyra.toml if not, then rerun: gen services.
  3. Bench and eval GPU 0 (docs/benchmarks.md).
  4. On each device: set LYRA_API_KEY, then /plugin marketplace add vignesh-nagarajan-vn/Lyra-Server
NEXT
}

steps=("$@")
[[ ${#steps[@]} -gt 0 ]] || steps=("${STEPS_ALL[@]}")
for s in "${steps[@]}"; do
  declare -F "step_$s" >/dev/null || die "unknown step '$s' (steps: ${STEPS_ALL[*]})"
  "step_$s"
done
