#!/usr/bin/env bash
# WorkBuddy 自动签到管理面板 · 零容器轻量一键安装与运维脚本
# 适用平台：Linux（Debian / Ubuntu / Rocky / Alma / CentOS / Fedora）
# 运行形态：纯 Python 虚拟环境 + systemd 后台服务（不依赖容器引擎）

set -euo pipefail

SCRIPT_VERSION="1.0.0"
APP_REPO_DEFAULT="yys9253462-gif/workbuddy-checkin-panel"
APP_REF_DEFAULT="main"
DEFAULT_INSTALL_DIR="/opt/workbuddy-checkin-panel"
DEFAULT_SERVICE_NAME="workbuddy-checkin-panel"
DEFAULT_PORT="8765"

# 颜色定义（非终端输出时自动关闭）
if [ -t 2 ]; then
  C_RESET=$'\033[0m'
  C_BOLD=$'\033[1m'
  C_DIM=$'\033[2m'
  C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'
  C_RED=$'\033[31m'
  C_CYAN=$'\033[36m'
else
  C_RESET=""; C_BOLD=""; C_DIM=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_CYAN=""
fi

# 日志输出统一走 stderr，避免污染交互选择函数的 stdout 返回值
info() { printf '  %s▸%s %s\n' "$C_CYAN" "$C_RESET" "$*" >&2; }
ok()   { printf '  %s✓%s %s\n' "$C_GREEN" "$C_RESET" "$*" >&2; }
warn() { printf '  %s!%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
err()  { printf '  %s×%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()  { err "$*"; exit 1; }

# 自我定位（变量必须在定位逻辑之前声明）
INSTALL_DIR_SELF=""
SELF_PATH=""
SELF_NAME="$(basename "${0:-}")"
case "$SELF_NAME" in
  bash|sh|dash|ash|zsh|ksh|"") SELF_NAME="install.sh" ;;
esac
if [ -n "${0:-}" ] && [ -f "$0" ]; then
  SELF_PATH="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  _self_dir="$(dirname "$SELF_PATH")"
  if [ -f "$_self_dir/install.conf" ]; then
    INSTALL_DIR_SELF="$_self_dir"
  fi
fi

# 运行参数与显式传参标记
ASSUME_YES=0
DRY_RUN=0
AUTO_DEPS=1
SKIP_DNS_CHECK=0
PURGE_DATA=0

DO_STATUS=0
DO_UPGRADE=0
DO_UNINSTALL=0
DO_RESET_PWD=0
RESET_PWD_VAL=""

INSTALL_DIR=""
INSTALL_DIR_GIVEN=0
SERVICE_NAME=""
SERVICE_NAME_GIVEN=0
PANEL_PORT=""
PANEL_PORT_GIVEN=0
BIND_ADDR=""
BIND_ADDR_GIVEN=0
DOMAIN=""
DOMAIN_GIVEN=0
NO_DOMAIN=0
CADDY_MODE=""
CADDY_MODE_GIVEN=0
INIT_PASSWORD=""
APP_REPO="$APP_REPO_DEFAULT"
APP_REF="$APP_REF_DEFAULT"
SOURCE_DIR=""

# 共享 Caddy 修改中断保护状态
CADDY_FILE=""
CADDY_BACKUP=""
CADDY_BACKED_UP=0
CADDY_MARKER_ID=""

on_signal() {
  printf '\n' >&2
  warn "收到中断信号，正在检查需要还原的配置..."
  if [ "$CADDY_BACKED_UP" = "1" ] && [ -n "$CADDY_BACKUP" ] && [ -f "$CADDY_BACKUP" ] && [ -n "$CADDY_FILE" ]; then
    cp "$CADDY_BACKUP" "$CADDY_FILE" 2>/dev/null || true
    if command -v caddy >/dev/null 2>&1; then
      caddy validate --config "$CADDY_FILE" >/dev/null 2>&1 && systemctl reload caddy >/dev/null 2>&1 || true
    fi
    ok "已把共享反向代理配置还原到修改前状态"
  fi
  warn "若刚才已进行到创建目录或启动服务阶段，可能有部分文件残留；直接重跑本脚本即可自动接续。"
  exit 130
}
trap on_signal INT TERM

# 写操作包装器（支持 --dry-run）
run_cmd() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '  %s[预演]%s %s\n' "$C_DIM" "$C_RESET" "$*" >&2
    return 0
  fi
  "$@"
}

# 命令前缀辅助（兼容无 sudo 的纯 root 精简系统）
need_root_msg() {
  if command -v sudo >/dev/null 2>&1; then
    printf 'sudo bash %s' "$1"
  else
    printf 'su -c "bash %s"' "$1"
  fi
}

require_root() {
  if [ "$DRY_RUN" = "1" ]; then
    return 0
  fi
  if [ "$(id -u)" -ne 0 ]; then
    die "此操作需要管理员权限，请改用：$(need_root_msg "$SELF_NAME") $*"
  fi
}

# 拼错参数编辑距离提示
_levdist() {
  local a="$1" b="$2"
  local la=${#a} lb=${#b} i j cost
  local -a prev curr
  for ((j=0; j<=lb; j++)); do prev[$j]=$j; done
  for ((i=1; i<=la; i++)); do
    curr[0]=$i
    for ((j=1; j<=lb; j++)); do
      if [ "${a:i-1:1}" = "${b:j-1:1}" ]; then cost=0; else cost=1; fi
      local d1=$(( prev[j] + 1 ))
      local d2=$(( curr[j-1] + 1 ))
      local d3=$(( prev[j-1] + cost ))
      local m=$d1
      [ $d2 -lt $m ] && m=$d2
      [ $d3 -lt $m ] && m=$d3
      curr[$j]=$m
    done
    for ((j=0; j<=lb; j++)); do prev[$j]=${curr[$j]}; done
  done
  printf '%s' "${prev[$lb]}"
}

suggest_arg() {
  local raw="$1"
  local had_dash=0
  case "$raw" in -*) had_dash=1 ;; esac
  local norm
  norm="$(printf '%s' "$raw" | sed 's/^-*//' | tr '[:upper:]' '[:lower:]')"
  local len=${#norm} max_d=2
  if [ "$len" -ge 8 ]; then max_d=5; elif [ "$len" -ge 5 ]; then max_d=4; fi
  local best="" best_d=999
  local cand
  for cand in help yes dry-run status upgrade uninstall reset-password dir service-name port bind domain no-domain caddy-mode password repo ref source-dir skip-dns-check no-deps purge; do
    local d
    d="$(_levdist "$norm" "$cand")"
    if [ "$d" -lt "$best_d" ]; then
      best_d="$d"
      best="--$cand"
    fi
  done
  if [ "$best_d" -le "$max_d" ] && { [ "$best_d" -gt 0 ] || [ "$had_dash" = "0" ]; }; then
    err "无法识别参数「$raw」，你是不是想输入：$best ？"
  else
    err "无法识别参数「$raw」，请运行 --help 查看完整用法。"
  fi
  exit 2
}

show_help() {
  cat >&2 <<EOF
WorkBuddy 自动签到管理面板 · 零容器一键安装与运维脚本 v${SCRIPT_VERSION}

用法：
  bash ${SELF_NAME} [选项]

常用运维命令：
  --status                 查看服务状态、监听端口、访问地址与近期日志（只读）
  --upgrade                原地升级面板程序并做健康门禁校验（失败自动回滚）
  --uninstall              停止并移除后台服务与反向代理配置（默认保留数据）
  --purge                  配合 --uninstall 使用，一并删除全部账号数据与日志
  --reset-password [密码]  重置网页管理员密码（不填则自动生成随机强密码）
  --help                   显示本帮助说明

安装配置选项（支持全自动非交互）：
  -y, --yes                跳过所有交互提问，直接采用默认值或命令行参数
  --dry-run                仅预演安装流程，不实际修改系统与文件
  --dir <路径>             安装目录（默认：${DEFAULT_INSTALL_DIR}）
  --service-name <名称>    系统服务名（默认：${DEFAULT_SERVICE_NAME}）
  --port <端口|auto>       监听端口，支持 auto 自动避让占用（默认：${DEFAULT_PORT}）
  --bind <地址>            监听网卡地址（默认：绑域名时 127.0.0.1，否则 0.0.0.0）
  --domain <域名>          绑定域名并自动配置 HTTPS 反向代理（复用宿主 Caddy）
  --no-domain              不绑定域名（重跑时显式摘除此前绑定的域名配置）
  --caddy-mode <模式>      反向代理模式：auto（自动探测）/ host（宿主 Caddy）/ none
  --password <密码>        指定初始管理员密码（至少 8 位；不填则自动随机生成）
  --source-dir <路径>      直接从本机已有源码目录安装（离线或测试机验收专用）
  --repo <仓库>            源码仓库地址（默认：${APP_REPO_DEFAULT}）
  --ref <分支或标签>       源码分支或标签（默认：${APP_REF_DEFAULT}）
  --skip-dns-check         跳过域名解析归属校验（套 CDN 回源时使用）
  --no-deps                禁止自动安装系统缺失依赖，仅提示手动命令
EOF
}

# 交互函数（菜单与提示全走 stderr，支持中文回答，区分 EOF）
ask_text() {
  local prompt="$1" def="$2" ans=""
  if [ "$ASSUME_YES" = "1" ] || [ ! -t 0 ]; then
    printf '%s' "$def"
    return 0
  fi
  printf '  %s [%s]: ' "$prompt" "$def" >&2
  if ! IFS= read -r ans; then
    warn "读取不到输入，采用默认值：$def"
    printf '%s' "$def"
    return 0
  fi
  ans="$(printf '%s' "$ans" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
  printf '%s' "${ans:-$def}"
}

ask_yn() {
  local prompt="$1" def="${2:-n}" is_confirm="${3:-0}" ans="" hint="[y/N]"
  [ "$def" = "y" ] && hint="[Y/n]"
  if [ "$ASSUME_YES" = "1" ]; then
    [ "$def" = "y" ] && return 0 || return 1
  fi
  if [ ! -t 0 ]; then
    if [ "$is_confirm" = "1" ]; then
      warn "非交互终端无法确认操作，默认取消。"
      return 1
    fi
    [ "$def" = "y" ] && return 0 || return 1
  fi
  while true; do
    printf '  %s %s: ' "$prompt" "$hint" >&2
    if ! IFS= read -r ans; then
      if [ "$is_confirm" = "1" ]; then
        warn "输入已结束，确认操作按取消处理。"
        return 1
      fi
      warn "输入已结束，采用默认值：$def"
      [ "$def" = "y" ] && return 0 || return 1
    fi
    ans="$(printf '%s' "$ans" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    if [ -z "$ans" ]; then
      [ "$def" = "y" ] && return 0 || return 1
    fi
    case "$ans" in
      y|Y|yes|YES|Yes|true|1|是|是的|好|好的|对|要|嗯|可以|行|确定) return 0 ;;
      n|N|no|NO|No|false|0|否|不|不要|不用|不是|取消) return 1 ;;
      *) warn "没看懂「$ans」，请输入 y（是）或 n（否），直接回车使用默认值。" ;;
    esac
  done
}

choose_menu() {
  local title="$1"; shift
  local -a opts=("$@")
  local count=${#opts[@]} i ans=""
  if [ "$ASSUME_YES" = "1" ] || [ ! -t 0 ]; then
    printf '1'
    return 0
  fi
  printf '\n  %s%s%s\n' "$C_BOLD" "$title" "$C_RESET" >&2
  for ((i=0; i<count; i++)); do
    printf '    %d) %s\n' "$((i+1))" "${opts[$i]}" >&2
  done
  while true; do
    printf '  请输入序号 [1-%d]（回车默认 1）: ' "$count" >&2
    if ! IFS= read -r ans; then
      printf '0'
      return 0
    fi
    ans="$(printf '%s' "$ans" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [ -z "$ans" ] && ans="1"
    if [[ "$ans" =~ ^[0-9]+$ ]] && [ "$ans" -ge 1 ] && [ "$ans" -le "$count" ]; then
      printf '%s' "$ans"
      return 0
    fi
    warn "请输入 1 到 $count 之间的数字。"
  done
}

# 参数合法性校验（解析时即拦截，不留静默坏配置）
validate_port() {
  local p="$1"
  if [ "$p" = "auto" ]; then return 0; fi
  if ! [[ "$p" =~ ^[0-9]+$ ]] || [ "$p" -lt 1024 ] || [ "$p" -gt 65535 ]; then
    die "端口无效「$p」：请填 1024 到 65535 之间的整数，或填 auto 自动分配。"
  fi
}

validate_service_name() {
  local s="$1"
  if ! [[ "$s" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]{1,48}$ ]]; then
    die "服务名称无效「$s」：仅允许字母、数字、点、下划线和短横线（长度 2–49）。"
  fi
}

validate_abs_dir() {
  local d="$1"
  case "$d" in
    /*) ;;
    *) die "目录路径必须是绝对路径（以 / 开头），当前值：$d" ;;
  esac
  if [ "$d" = "/" ] || [ "$d" = "/opt" ] || [ "$d" = "/etc" ] || [ "$d" = "/usr" ] || [ "$d" = "/var" ]; then
    die "为了系统安全，不允许直接使用系统关键根目录：$d"
  fi
}

clean_domain() {
  local raw="$1"
  raw="$(printf '%s' "$raw" | sed -E 's|^[[:space:]]*https?://||i; s|/.*$||; s|:[0-9]+$||; s|[[:space:]]*$||' | tr '[:upper:]' '[:lower:]')"
  printf '%s' "$raw"
}

validate_domain() {
  local d="$1"
  [ -z "$d" ] && return 0
  if ! [[ "$d" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]; then
    die "域名格式无效「$d」：请输入标准域名（例如 checkin.example.com）。"
  fi
}

validate_caddy_mode() {
  case "$1" in
    auto|host|none|"") return 0 ;;
    *) die "反向代理模式无效「$1」：仅支持 auto、host 或 none。" ;;
  esac
}

validate_bind_addr() {
  case "$1" in
    127.0.0.1|0.0.0.0|::1|::|"") return 0 ;;
    *)
      if [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then return 0; fi
      die "监听地址无效「$1」：请填 127.0.0.1、0.0.0.0 或具体本机网卡地址。"
      ;;
  esac
}

# 安全解析状态文件（白名单键值解析，绝不 source 防代码注入）
load_state_file() {
  local conf="$1"
  local valid_keys=0 total_lines=0 line k v
  [ -f "$conf" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    line="$(printf '%s' "$line" | tr -d '\r')"
    case "$line" in ""|\#*) continue ;; esac
    total_lines=$((total_lines + 1))
    case "$line" in *=*) ;; *) continue ;; esac
    k="${line%%=*}"
    v="${line#*=}"
    case "$k" in
      SAVED_SERVICE_NAME|SAVED_PORT|SAVED_BIND|SAVED_DOMAIN|SAVED_CADDY_MODE|SAVED_CADDY_FILE|SAVED_APP_REPO|SAVED_APP_REF|SAVED_SCRIPT_VERSION)
        printf -v "$k" '%s' "$v"
        valid_keys=$((valid_keys + 1))
        ;;
    esac
  done < "$conf"
  if [ "$total_lines" -gt 0 ] && [ "$valid_keys" -eq 0 ]; then
    warn "状态文件 $conf 存在内容但无有效字段，可能已被手工改坏。"
    return 1
  fi
  return 0
}

need_state() {
  local conf="$INSTALL_DIR/install.conf"
  if [ ! -d "$INSTALL_DIR" ]; then
    die "目录 $INSTALL_DIR 不存在，这台机器上尚未安装本面板。请直接运行：bash ${SELF_NAME}"
  fi
  if [ ! -r "$INSTALL_DIR" ]; then
    die "没有权限读取目录 $INSTALL_DIR，请改用管理员权限执行：$(need_root_msg "$SELF_NAME") --dir $INSTALL_DIR --status"
  fi
  if [ ! -f "$conf" ]; then
    die "目录 $INSTALL_DIR 存在但缺少 install.conf，多半是上次安装中途中断；请直接重跑安装命令接续完成。"
  fi
  if [ ! -r "$conf" ]; then
    die "没有权限读取状态文件 $conf，请改用管理员权限执行。"
  fi
  load_state_file "$conf" || die "无法读取状态文件 $conf。"
}

save_state_file() {
  local conf="$INSTALL_DIR/install.conf"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将写入状态文件 $conf 并保存脚本副本至 $INSTALL_DIR/install.sh"
    return 0
  fi
  umask 077
  cat > "$conf" <<EOF
# WorkBuddy 自动签到面板安装状态（由 install.sh 维护，请勿手工执行）
SAVED_SCRIPT_VERSION=${SCRIPT_VERSION}
SAVED_SERVICE_NAME=${SERVICE_NAME}
SAVED_PORT=${PANEL_PORT}
SAVED_BIND=${BIND_ADDR}
SAVED_DOMAIN=${DOMAIN}
SAVED_CADDY_MODE=${CADDY_MODE}
SAVED_CADDY_FILE=${CADDY_FILE}
SAVED_APP_REPO=${APP_REPO}
SAVED_APP_REF=${APP_REF}
EOF
  chmod 600 "$conf"
  if [ -n "$SELF_PATH" ] && [ -f "$SELF_PATH" ] && [ "$SELF_PATH" != "$INSTALL_DIR/install.sh" ]; then
    cp "$SELF_PATH" "$INSTALL_DIR/install.sh"
    chmod 755 "$INSTALL_DIR/install.sh"
  fi
}

# 端口探测与避让（包含宿主监听端口与 iptables NAT 转发占用区间）
collect_used_ports() {
  {
    ss -ltnH 2>/dev/null | awk '{print $4}' | sed 's/.*://'
    if command -v docker >/dev/null 2>&1; then
      docker ps --format '{{.Ports}}' 2>/dev/null | tr ',' '\n' | sed -n 's/.*:\([0-9][0-9]*\)->.*/\1/p'
    fi
  } | grep -E '^[0-9]+$' | sort -nu
}

collect_reserved_ranges() {
  if ! command -v iptables >/dev/null 2>&1; then return 0; fi
  iptables -t nat -S PREROUTING 2>/dev/null | awk '
    match($0, /--dport ([0-9]+):([0-9]+)/, m) { print m[1] "-" m[2] }
    match($0, /--dport ([0-9]+) /, m) { print m[1] "-" m[1] }
  ' || true
}

port_in_ranges() {
  local p="$1" ranges="$2" r s e
  while IFS= read -r r; do
    [ -z "$r" ] && continue
    s="${r%%-*}"; e="${r#*-}"
    if [ "$p" -ge "$s" ] && [ "$p" -le "$e" ]; then
      return 0
    fi
  done <<< "$ranges"
  return 1
}

port_is_owned_by_self() {
  local p="$1"
  if [ -f "/etc/systemd/system/${SERVICE_NAME}.service" ] && systemctl is-active --quiet "${SERVICE_NAME}" 2>/dev/null; then
    local pid
    pid="$(systemctl show -p MainPID --value "${SERVICE_NAME}" 2>/dev/null || true)"
    if [ -n "$pid" ] && [ "$pid" != "0" ]; then
      ss -ltnpH 2>/dev/null | grep -E ":${p}[[:space:]]" | grep -q "pid=${pid}," && return 0
    fi
  fi
  return 1
}

pick_free_port() {
  local start_p="${1:-$DEFAULT_PORT}" used ranges p
  used="$(collect_used_ports)"
  ranges="$(collect_reserved_ranges)"
  for ((p=start_p; p<=65000; p++)); do
    if printf '%s\n' "$used" | grep -qx "$p"; then
      if port_is_owned_by_self "$p"; then
        printf '%s' "$p"
        return 0
      fi
      continue
    fi
    if [ -n "$ranges" ] && port_in_ranges "$p" "$ranges"; then
      continue
    fi
    printf '%s' "$p"
    return 0
  done
  die "未能找到可用空闲端口，请手工通过 --port 指定。"
}

check_chosen_port() {
  local p="$1" used ranges
  used="$(collect_used_ports)"
  ranges="$(collect_reserved_ranges)"
  if printf '%s\n' "$used" | grep -qx "$p"; then
    if ! port_is_owned_by_self "$p"; then
      die "端口 $p 已被其他程序占用，请换用 --port auto 自动挑选空闲端口。"
    fi
  fi
  if [ -n "$ranges" ] && port_in_ranges "$p" "$ranges"; then
    die "端口 $p 落在本机防火墙转发占用区间内，请换用其他端口或 --port auto。"
  fi
}

# 资源体检（只提醒不硬拦）
check_system_resources() {
  local mem_kb avail_mb
  mem_kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || true)"
  if [[ "$mem_kb" =~ ^[0-9]+$ ]] && [ "$mem_kb" -lt 400000 ]; then
    warn "当前机器物理内存低于 400 兆，建议添加虚拟内存防止系统资源吃紧。"
  fi
  avail_mb="$(df -Pm / 2>/dev/null | awk 'NR==2{print $4}' || true)"
  if [[ "$avail_mb" =~ ^[0-9]+$ ]] && [ "$avail_mb" -lt 512 ]; then
    warn "根分区剩余空间不足 512 兆（当前 ${avail_mb} 兆），请留意磁盘空间。"
  fi
}

# 自动探测并补齐系统依赖（不盲信安装器退出码，强制核验真实可用）
python_ready() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c 'import sys; assert sys.version_info >= (3, 10)' >/dev/null 2>&1 || return 1
  python3 -m venv --help >/dev/null 2>&1 || return 1
  python3 -c 'import ensurepip' >/dev/null 2>&1 || return 1
  return 0
}

detect_pkg_mgr() {
  if command -v apt-get >/dev/null 2>&1; then printf 'apt'; return; fi
  if command -v dnf >/dev/null 2>&1; then printf 'dnf'; return; fi
  if command -v yum >/dev/null 2>&1; then printf 'yum'; return; fi
  printf 'none'
}

ensure_dependencies() {
  local need_curl=0 need_py=0 need_git=0
  command -v curl >/dev/null 2>&1 || need_curl=1
  python_ready || need_py=1
  if [ -z "$SOURCE_DIR" ]; then
    command -v git >/dev/null 2>&1 || need_git=1
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    die "当前系统未检测到 systemd 服务管理器，无法注册后台托管服务。"
  fi
  if [ "$need_curl" = "0" ] && [ "$need_py" = "0" ] && [ "$need_git" = "0" ]; then
    ok "基础运行环境齐全（$(python3 --version 2>&1)）"
    return 0
  fi
  if [ "$AUTO_DEPS" = "0" ]; then
    die "缺少运行依赖（需要 python3 >= 3.10、python3-venv、curl），且指定了 --no-deps；请先手动安装后重试。"
  fi

  local pm
  pm="$(detect_pkg_mgr)"
  info "正在自动补齐缺失依赖（包管理器：$pm）..."
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将通过 $pm 安装 python3、python3-venv、curl、git"
    return 0
  fi

  case "$pm" in
    apt)
      export DEBIAN_FRONTEND=noninteractive
      apt-get update -qq
      local py_minor
      py_minor="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
      apt-get install -y -qq curl ca-certificates git python3 python3-venv python3-pip >/dev/null 2>&1 || true
      if [ -n "$py_minor" ] && ! python_ready; then
        apt-get install -y -qq "python${py_minor}-venv" >/dev/null 2>&1 || true
      fi
      ;;
    dnf|yum)
      "$pm" install -y -q curl ca-certificates git python3 python3-pip >/dev/null 2>&1 || true
      ;;
    *)
      die "无法识别当前发行版包管理器，请手动安装 python3（>=3.10）、python3-venv 与 curl 后重试。"
      ;;
  esac

  command -v curl >/dev/null 2>&1 || die "自动安装 curl 失败，请手动安装后重试。"
  python_ready || die "当前机器 Python 3.10+ 或 venv 模块不可用（当前：$(python3 --version 2>&1 || echo 未安装)），请补装 python3-venv 后重试。"
  ok "系统依赖补齐并核验通过（$(python3 --version 2>&1)）"
}

# 获取公网 IP（仅用于域名 DNS 预检与收尾提示）
get_public_ip() {
  local u ip=""
  for u in https://api.ipify.org https://ifconfig.me/ip https://ipv4.icanhazip.com; do
    ip="$(curl -s --max-time 6 "$u" 2>/dev/null | tr -d '[:space:]' || true)"
    case "$ip" in
      *[!0-9.]*|"") ip="" ;;
      *) printf '%s' "$ip"; return 0 ;;
    esac
  done
  printf ''
}

# 检测共享宿主 Caddy
detect_host_caddy_file() {
  if ! command -v caddy >/dev/null 2>&1; then
    return 1
  fi
  local f
  for f in /etc/caddy/Caddyfile /usr/local/etc/caddy/Caddyfile; do
    if [ -f "$f" ]; then
      printf '%s' "$f"
      return 0
    fi
  done
  return 1
}

check_domain_dns_matches() {
  local dom="$1" pub_ip resolved
  [ "$SKIP_DNS_CHECK" = "1" ] && return 0
  pub_ip="$(get_public_ip)"
  [ -z "$pub_ip" ] && { warn "未能获取本机公网地址，已跳过域名解析比对。"; return 0; }
  resolved="$(getent ahostsv4 "$dom" 2>/dev/null | awk '{print $1}' | sort -u || true)"
  if [ -z "$resolved" ]; then
    die "域名 $dom 尚未解析出 IPv4 记录。请先添加 A 记录指向 $pub_ip，或加 --skip-dns-check 跳过检查。"
  fi
  if ! printf '%s\n' "$resolved" | grep -qx "$pub_ip"; then
    die "域名 $dom 当前解析到（$(printf '%s' "$resolved" | tr '\n' ' ')），并非本机公网地址 $pub_ip。若套了 CDN 回源，请追加 --skip-dns-check 重试。"
  fi
  ok "域名解析核验通过：$dom → $pub_ip"
}

strip_caddy_managed_block() {
  local cfg="$1" marker="$2" tmp
  tmp="$(mktemp)"
  awk -v s="# >>> ${marker} managed block" -v e="# <<< ${marker} managed block <<<" '
    index($0, s) == 1 { skip = 1; next }
    index($0, e) == 1 { skip = 0; next }
    !skip { print }
  ' "$cfg" > "$tmp"
  cat "$tmp" > "$cfg"
  rm -f "$tmp"
}

prune_own_caddy_backups() {
  local cfg="$1" dir base f
  dir="$(dirname "$cfg")"
  base="$(basename "$cfg")"
  ls -1t "$dir/$base".bak-*-preWbCheckinPanel 2>/dev/null | tail -n +4 | while IFS= read -r f; do
    rm -f "$f"
  done
}

apply_host_caddy_domain() {
  local cfg="$1" dom="$2" port="$3" marker="$SERVICE_NAME"
  CADDY_FILE="$cfg"
  CADDY_MARKER_ID="$marker"

  # 冲突预检（先排除自己的旧标记块，再检查该域名是否已被其他配置占用）
  local stripped_tmp
  stripped_tmp="$(mktemp)"
  cp "$cfg" "$stripped_tmp"
  strip_caddy_managed_block "$stripped_tmp" "$marker"
  if grep -Eq "^[[:space:]]*(https?://)?${dom}([[:space:],{]|$)" "$stripped_tmp"; then
    rm -f "$stripped_tmp"
    die "域名 $dom 在 $cfg 中已被其他站点占用，为保护现有生产站点已中止操作。"
  fi
  rm -f "$stripped_tmp"

  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将备份 $cfg，追加 $dom → 127.0.0.1:${port} 标记块并校验重载 Caddy"
    return 0
  fi

  CADDY_BACKUP="${cfg}.bak-$(date +%Y%m%d-%H%M%S)-preWbCheckinPanel"
  cp "$cfg" "$CADDY_BACKUP"
  CADDY_BACKED_UP=1

  strip_caddy_managed_block "$cfg" "$marker"
  cat >> "$cfg" <<EOF

# >>> ${marker} managed block —— 由 install.sh 维护，请勿手改 ($(date '+%Y-%m-%d %H:%M:%S')) >>>
${dom} {
    encode gzip
    reverse_proxy 127.0.0.1:${port}
}
# <<< ${marker} managed block <<<
EOF

  if ! caddy validate --config "$cfg" >/dev/null 2>&1; then
    cp "$CADDY_BACKUP" "$cfg"
    CADDY_BACKED_UP=0
    die "Caddy 配置校验失败，已自动回滚到修改前备份，原站点不受影响。"
  fi
  if ! systemctl reload caddy >/dev/null 2>&1; then
    cp "$CADDY_BACKUP" "$cfg"
    systemctl reload caddy >/dev/null 2>&1 || true
    CADDY_BACKED_UP=0
    die "Caddy 重载失败，已自动回滚到修改前备份。"
  fi
  CADDY_BACKED_UP=0
  prune_own_caddy_backups "$cfg"
  ok "已安全接入宿主 Caddy 并自动托管 HTTPS 证书：https://${dom}"
}

remove_host_caddy_domain() {
  local cfg="$1" marker="$2"
  [ -n "$cfg" ] && [ -f "$cfg" ] || return 0
  if ! grep -q "# >>> ${marker} managed block" "$cfg" 2>/dev/null; then
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将从 $cfg 摘除 ${marker} 标记块并重载 Caddy"
    return 0
  fi
  CADDY_FILE="$cfg"
  CADDY_BACKUP="${cfg}.bak-$(date +%Y%m%d-%H%M%S)-preWbCheckinPanel"
  cp "$cfg" "$CADDY_BACKUP"
  CADDY_BACKED_UP=1
  strip_caddy_managed_block "$cfg" "$marker"
  if caddy validate --config "$cfg" >/dev/null 2>&1 && systemctl reload caddy >/dev/null 2>&1; then
    CADDY_BACKED_UP=0
    prune_own_caddy_backups "$cfg"
    ok "已从宿主 Caddy 干净摘除域名反代配置并重载"
  else
    cp "$CADDY_BACKUP" "$cfg"
    systemctl reload caddy >/dev/null 2>&1 || true
    CADDY_BACKED_UP=0
    warn "摘除 Caddy 配置后重载失败，已自动还原备份，请人工检查 $cfg"
  fi
}

print_manual_nginx_snippet() {
  local dom="$1" port="$2"
  cat >&2 <<EOF

  ${C_YELLOW}未检测到可自动接管的宿主 Caddy，你可以把以下片段粘贴到自己的 Nginx 站点配置中：${C_RESET}
    server {
        listen 80;
        server_name ${dom};
        location / {
            proxy_pass http://127.0.0.1:${port};
            proxy_set_header Host \$host;
            proxy_set_header X-Real-IP \$remote_addr;
            proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto \$scheme;
            proxy_buffering off;
            proxy_read_timeout 300s;
        }
    }
EOF
}

# 拉取或同步程序源码（绝不覆写 data/ 目录）
sync_app_code() {
  local target_app="$INSTALL_DIR/app"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将同步源码到 $target_app（保留 $INSTALL_DIR/data 不动）"
    return 0
  fi
  mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/data"
  chmod 700 "$INSTALL_DIR/data"

  local stage
  stage="$(mktemp -d)"
  if [ -n "$SOURCE_DIR" ]; then
    [ -d "$SOURCE_DIR/panel" ] && [ -f "$SOURCE_DIR/engine/workbuddy_daily.py" ] || {
      rm -rf "$stage"
      die "指定的本地源码目录不完整：$SOURCE_DIR"
    }
    cp -a "$SOURCE_DIR/panel" "$stage/panel"
    cp -a "$SOURCE_DIR/engine" "$stage/engine"
    cp -a "$SOURCE_DIR/requirements.txt" "$stage/requirements.txt"
    [ -f "$SOURCE_DIR/LICENSE" ] && cp -a "$SOURCE_DIR/LICENSE" "$stage/LICENSE"
    [ -f "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" ] && cp -a "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"
  else
    info "正在从仓库 ${APP_REPO}（分支 ${APP_REF}）获取程序源码..."
    local cloned=0
    if command -v git >/dev/null 2>&1; then
      if git clone --depth 1 -b "$APP_REF" "https://github.com/${APP_REPO}.git" "$stage/repo" >/dev/null 2>&1; then
        cloned=1
      fi
    fi
    if [ "$cloned" = "0" ]; then
      local zip_url="https://codeload.github.com/${APP_REPO}/zip/refs/heads/${APP_REF}"
      curl -fsSL --proto '=https' --tlsv1.2 "$zip_url" -o "$stage/src.zip" || {
        rm -rf "$stage"
        die "拉取源码失败，请检查服务器访问 GitHub 网络连通性，或通过 --source-dir 指定本地目录。"
      }
      python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$stage/src.zip" "$stage/unzipped"
      local top_dir
      top_dir="$(find "$stage/unzipped" -maxdepth 1 -mindepth 1 -type d | head -1)"
      [ -n "$top_dir" ] || { rm -rf "$stage"; die "源码压缩包解包异常。"; }
      mv "$top_dir" "$stage/repo"
    fi
    [ -f "$stage/repo/panel/server.py" ] && [ -f "$stage/repo/engine/workbuddy_daily.py" ] || {
      rm -rf "$stage"
      die "拉取到的源码缺少核心文件（panel/server.py 或 engine/workbuddy_daily.py），已中止安装。"
    }
    mv "$stage/repo/panel" "$stage/panel"
    mv "$stage/repo/engine" "$stage/engine"
    mv "$stage/repo/requirements.txt" "$stage/requirements.txt"
    [ -f "$stage/repo/LICENSE" ] && mv "$stage/repo/LICENSE" "$stage/LICENSE"
    [ -f "$stage/repo/THIRD_PARTY_NOTICES.md" ] && mv "$stage/repo/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"
  fi

  # 编译门禁：先核验关键模块语法无误，再切换上线目录
  python3 -m py_compile "$stage/panel/server.py" "$stage/panel/storage.py" "$stage/panel/runner.py" "$stage/engine/workbuddy_daily.py" || {
    rm -rf "$stage"
    die "程序语法核验未通过，已拒绝替换上线目录。"
  }

  rm -rf "${target_app}.new"
  mkdir -p "${target_app}.new"
  cp -a "$stage/panel" "${target_app}.new/panel"
  cp -a "$stage/engine" "${target_app}.new/engine"
  cp -a "$stage/requirements.txt" "${target_app}.new/requirements.txt"
  [ -f "$stage/LICENSE" ] && cp -a "$stage/LICENSE" "${target_app}.new/LICENSE"
  [ -f "$stage/THIRD_PARTY_NOTICES.md" ] && cp -a "$stage/THIRD_PARTY_NOTICES.md" "${target_app}.new/THIRD_PARTY_NOTICES.md"
  rm -rf "$stage"

  rm -rf "${target_app}.prev"
  [ -d "$target_app" ] && mv "$target_app" "${target_app}.prev"
  mv "${target_app}.new" "$target_app"
  ok "程序代码已就位并完成语法核验"
}

setup_python_venv() {
  local venv_dir="$INSTALL_DIR/.venv"
  local req_file="$INSTALL_DIR/app/requirements.txt"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将创建隔离运行环境 $venv_dir 并安装最小依赖（requests）"
    return 0
  fi
  if [ ! -x "$venv_dir/bin/python" ]; then
    info "正在创建独立运行环境（仅安装 requests，几秒内完成）..."
    python3 -m venv "$venv_dir"
  fi
  "$venv_dir/bin/pip" install --disable-pip-version-check -q -r "$req_file" || {
    warn "默认软件源安装失败，尝试国内清华镜像源..."
    "$venv_dir/bin/pip" install --disable-pip-version-check -q -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$req_file" || \
      die "安装 Python 依赖 requests 失败，请检查服务器外网连接。"
  }
  "$venv_dir/bin/python" -c "import requests" >/dev/null 2>&1 || die "虚拟环境依赖自检失败（无法导入 requests）。"
  ok "独立运行环境准备完毕"
}

write_systemd_service() {
  local unit_file="/etc/systemd/system/${SERVICE_NAME}.service"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将写入系统服务 $unit_file（监听 ${BIND_ADDR}:${PANEL_PORT}）并开机自启"
    return 0
  fi
  cat > "$unit_file" <<EOF
[Unit]
Description=WorkBuddy 自动签到管理面板 (${SERVICE_NAME})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}/app
Environment=TZ=Asia/Shanghai
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONUTF8=1
ExecStart=${INSTALL_DIR}/.venv/bin/python -m panel.server --host ${BIND_ADDR} --port ${PANEL_PORT} --data-dir ${INSTALL_DIR}/data --engine-dir ${INSTALL_DIR}/app/engine
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
LimitNOFILE=4096

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable "${SERVICE_NAME}" >/dev/null 2>&1
  systemctl restart "${SERVICE_NAME}"
}

verify_panel_health() {
  local port="$1" i body=""
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将轮询 http://127.0.0.1:${port}/api/health 核验服务存活"
    return 0
  fi
  for i in 1 2 3 4 5 6 7 8 9 10; do
    body="$(curl -fsS --max-time 3 "http://127.0.0.1:${port}/api/health" 2>/dev/null || true)"
    if printf '%s' "$body" | grep -q '"service": *"workbuddy-checkin-panel"' && printf '%s' "$body" | grep -q '"ok": *true'; then
      ok "面板健康接口核验通过（127.0.0.1:${port}）"
      return 0
    fi
    sleep 1
  done
  err "面板服务未能通过健康接口核验，最近日志如下："
  journalctl -u "${SERVICE_NAME}" -n 20 --no-pager >&2 || true
  return 1
}

# ---------------- 运维子命令实现 ----------------

do_status() {
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  local bind="${SAVED_BIND:-0.0.0.0}"
  local dom="${SAVED_DOMAIN:-}"
  printf '\n  %sWorkBuddy 自动签到面板 · 运行状态%s\n' "$C_BOLD" "$C_RESET"
  printf '  安装目录：%s\n' "$INSTALL_DIR"
  printf '  系统服务：%s\n' "$svc"
  printf '  监听地址：%s:%s\n' "$bind" "$port"
  if [ -n "$dom" ]; then
    printf '  绑定域名：https://%s\n' "$dom"
  else
    printf '  绑定域名：未绑定（按端口访问）\n'
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    ok "后台服务状态：运行中"
  else
    err "后台服务状态：未运行（可尝试：systemctl start ${svc}）"
  fi
  local health
  health="$(curl -fsS --max-time 3 "http://127.0.0.1:${port}/api/health" 2>/dev/null || true)"
  if printf '%s' "$health" | grep -q '"ok": *true'; then
    ok "本地健康探针：正常响应"
  else
    err "本地健康探针：无响应（http://127.0.0.1:${port}/api/health）"
  fi
  if [ -f "$INSTALL_DIR/app/panel/server.py" ] && [ -f "$INSTALL_DIR/app/engine/workbuddy_daily.py" ]; then
    local eng_ver
    eng_ver="$(grep -m1 -oE 'v[0-9]+\.[0-9]+(\.[0-9]+)?' "$INSTALL_DIR/app/engine/workbuddy_daily.py" 2>/dev/null || echo '未知')"
    ok "核心文件完整（签到引擎 ${eng_ver}）"
  else
    err "核心文件缺失，请执行升级或重装修复"
  fi
  if command -v journalctl >/dev/null 2>&1; then
    printf '\n  最近 8 条服务日志：\n'
    journalctl -u "$svc" -n 8 --no-pager 2>/dev/null | sed 's/^/    /' || true
  fi
}

do_reset_password() {
  require_root "--reset-password"
  need_state
  local new_pwd="$RESET_PWD_VAL"
  if [ -z "$new_pwd" ]; then
    new_pwd="$(python3 -c 'import secrets; print(secrets.token_urlsafe(14))')"
  fi
  if [ "${#new_pwd}" -lt 8 ]; then
    die "新密码长度不能少于 8 位。"
  fi
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将重置面板管理员密码并注销全部旧会话"
    return 0
  fi
  (
    cd "$INSTALL_DIR/app"
    "$INSTALL_DIR/.venv/bin/python" -m panel.server \
      --data-dir "$INSTALL_DIR/data" \
      --engine-dir "$INSTALL_DIR/app/engine" \
      --init-password "$new_pwd"
  ) || die "重置密码失败。"
  ok "管理员密码已重置，所有旧浏览器会话已立即注销。"
  printf '\n  %s新管理员密码：%s%s\n\n' "$C_BOLD" "$new_pwd" "$C_RESET"
}

do_upgrade() {
  require_root "--upgrade"
  need_state
  SERVICE_NAME="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  PANEL_PORT="${SAVED_PORT:-$DEFAULT_PORT}"
  BIND_ADDR="${SAVED_BIND:-0.0.0.0}"
  DOMAIN="${SAVED_DOMAIN:-}"
  CADDY_MODE="${SAVED_CADDY_MODE:-auto}"
  CADDY_FILE="${SAVED_CADDY_FILE:-}"
  [ "$APP_REPO" = "$APP_REPO_DEFAULT" ] && [ -n "${SAVED_APP_REPO:-}" ] && APP_REPO="$SAVED_APP_REPO"
  [ "$APP_REF" = "$APP_REF_DEFAULT" ] && [ -n "${SAVED_APP_REF:-}" ] && APP_REF="$SAVED_APP_REF"

  info "开始带健康门禁的原地升级（数据目录 $INSTALL_DIR/data 保持原样）..."
  sync_app_code
  setup_python_venv
  if [ "$DRY_RUN" != "1" ]; then
    systemctl restart "${SERVICE_NAME}"
  fi
  if ! verify_panel_health "$PANEL_PORT"; then
    warn "新版健康检查未通过，正在自动回滚到上一版本..."
    if [ -d "$INSTALL_DIR/app.prev" ]; then
      rm -rf "$INSTALL_DIR/app"
      mv "$INSTALL_DIR/app.prev" "$INSTALL_DIR/app"
      systemctl restart "${SERVICE_NAME}" || true
      verify_panel_health "$PANEL_PORT" && ok "已成功回滚至上一版本并恢复运行" || err "回滚后服务仍未恢复，请排查日志"
    fi
    exit 1
  fi
  rm -rf "$INSTALL_DIR/app.prev" 2>/dev/null || true
  save_state_file
  ok "升级完成，全部健康核验通过！"
}

do_uninstall() {
  require_root "--uninstall"
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local caddy_cfg="${SAVED_CADDY_FILE:-}"
  local unit_file="/etc/systemd/system/${svc}.service"

  if [ "$ASSUME_YES" != "1" ]; then
    ask_yn "确认停止并卸载服务「${svc}」（默认会保留你的账号数据目录）？" "n" "1" || {
      info "已取消卸载。"
      exit 0
    }
  fi

  info "正在停止并移除后台服务 ${svc}..."
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将停用并删除 $unit_file、移除 $INSTALL_DIR/app 与 .venv"
  else
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "$unit_file"
    systemctl daemon-reload
    ok "已移除系统服务 ${svc}"
  fi

  if [ -n "$caddy_cfg" ]; then
    remove_host_caddy_domain "$caddy_cfg" "$svc"
  fi

  local remove_all="$PURGE_DATA"
  if [ "$remove_all" != "1" ] && [ "$ASSUME_YES" != "1" ] && [ -t 0 ]; then
    if ask_yn "是否连同账号令牌库与历史日志（$INSTALL_DIR/data）一并彻底删除？（不可恢复）" "n" "1"; then
      remove_all=1
    fi
  fi

  if [ "$DRY_RUN" = "1" ]; then
    if [ "$remove_all" = "1" ]; then
      info "[预演] 将彻底删除目录 $INSTALL_DIR"
    else
      info "[预演] 将保留数据目录 $INSTALL_DIR/data，仅删除程序与虚拟环境"
    fi
    return 0
  fi

  if [ "$remove_all" = "1" ]; then
    rm -rf "$INSTALL_DIR"
    ok "已彻底删除安装目录与所有数据：$INSTALL_DIR"
  else
    rm -rf "$INSTALL_DIR/app" "$INSTALL_DIR/app.prev" "$INSTALL_DIR/.venv" "$INSTALL_DIR/install.conf" "$INSTALL_DIR/install.sh"
    ok "服务已卸载完成；你的账号数据与日志已安全保留在：$INSTALL_DIR/data"
    info "以后若需重装，直接再次运行安装脚本并指定同一目录，原账号与配置都会自动恢复。"
  fi
}

# ---------------- 主安装流程 ----------------

parse_args() {
  while [ "$#" -gt 0 ]; do
    local arg="$1" val=""
    case "$arg" in
      --*=*)
        val="${arg#*=}"
        arg="${arg%%=*}"
        set -- "$arg" "$val" "${@:2}"
        ;;
    esac
    case "$1" in
      -h|--help) show_help; exit 0 ;;
      -y|--yes) ASSUME_YES=1; shift ;;
      --dry-run) DRY_RUN=1; shift ;;
      --no-deps) AUTO_DEPS=0; shift ;;
      --skip-dns-check) SKIP_DNS_CHECK=1; shift ;;
      --purge) PURGE_DATA=1; shift ;;
      --status) DO_STATUS=1; shift ;;
      --upgrade) DO_UPGRADE=1; shift ;;
      --uninstall) DO_UNINSTALL=1; shift ;;
      --reset-password)
        DO_RESET_PWD=1
        if [ "$#" -ge 2 ] && [[ "$2" != -* ]]; then
          RESET_PWD_VAL="$2"; shift 2
        else
          shift
        fi
        ;;
      --dir)
        [ "$#" -ge 2 ] || die "--dir 缺少路径参数"
        INSTALL_DIR="$2"; INSTALL_DIR_GIVEN=1; validate_abs_dir "$INSTALL_DIR"; shift 2 ;;
      --service-name)
        [ "$#" -ge 2 ] || die "--service-name 缺少名称参数"
        SERVICE_NAME="$2"; SERVICE_NAME_GIVEN=1; validate_service_name "$SERVICE_NAME"; shift 2 ;;
      --port)
        [ "$#" -ge 2 ] || die "--port 缺少端口参数"
        PANEL_PORT="$2"; PANEL_PORT_GIVEN=1; validate_port "$PANEL_PORT"; shift 2 ;;
      --bind)
        [ "$#" -ge 2 ] || die "--bind 缺少地址参数"
        BIND_ADDR="$2"; BIND_ADDR_GIVEN=1; validate_bind_addr "$BIND_ADDR"; shift 2 ;;
      --domain)
        [ "$#" -ge 2 ] || die "--domain 缺少域名参数"
        DOMAIN="$(clean_domain "$2")"; DOMAIN_GIVEN=1; validate_domain "$DOMAIN"; shift 2 ;;
      --no-domain) NO_DOMAIN=1; DOMAIN=""; DOMAIN_GIVEN=1; shift ;;
      --caddy-mode)
        [ "$#" -ge 2 ] || die "--caddy-mode 缺少模式参数"
        CADDY_MODE="$2"; CADDY_MODE_GIVEN=1; validate_caddy_mode "$CADDY_MODE"; shift 2 ;;
      --password)
        [ "$#" -ge 2 ] || die "--password 缺少密码参数"
        INIT_PASSWORD="$2"
        [ "${#INIT_PASSWORD}" -ge 8 ] || die "--password 密码长度不能少于 8 位"
        shift 2 ;;
      --repo)
        [ "$#" -ge 2 ] || die "--repo 缺少仓库参数"
        APP_REPO="$2"; shift 2 ;;
      --ref)
        [ "$#" -ge 2 ] || die "--ref 缺少分支或标签参数"
        APP_REF="$2"; shift 2 ;;
      --source-dir)
        [ "$#" -ge 2 ] || die "--source-dir 缺少目录参数"
        SOURCE_DIR="$2"; shift 2 ;;
      *) suggest_arg "$1" ;;
    esac
  done
}

prefill_from_saved() {
  local conf="$INSTALL_DIR/install.conf"
  [ -f "$conf" ] || return 0
  load_state_file "$conf" || return 0
  [ "$SERVICE_NAME_GIVEN" = "0" ] && [ -n "${SAVED_SERVICE_NAME:-}" ] && SERVICE_NAME="$SAVED_SERVICE_NAME"
  [ "$PANEL_PORT_GIVEN" = "0" ] && [ -n "${SAVED_PORT:-}" ] && PANEL_PORT="$SAVED_PORT"
  [ "$BIND_ADDR_GIVEN" = "0" ] && [ -n "${SAVED_BIND:-}" ] && BIND_ADDR="$SAVED_BIND"
  if [ "$NO_DOMAIN" != "1" ] && [ "$DOMAIN_GIVEN" = "0" ] && [ -n "${SAVED_DOMAIN:-}" ]; then
    DOMAIN="$SAVED_DOMAIN"
  fi
  [ "$CADDY_MODE_GIVEN" = "0" ] && [ -n "${SAVED_CADDY_MODE:-}" ] && CADDY_MODE="$SAVED_CADDY_MODE"
  [ -n "${SAVED_CADDY_FILE:-}" ] && CADDY_FILE="$SAVED_CADDY_FILE"
}

main() {
  parse_args "$@"

  # 确定安装目录（显式参数 > 自定位目录 > 默认目录）
  if [ "$INSTALL_DIR_GIVEN" = "0" ]; then
    INSTALL_DIR="${INSTALL_DIR_SELF:-$DEFAULT_INSTALL_DIR}"
  fi

  # 只读与卸载命令绝不触发自动安装依赖
  case "${DO_STATUS}${DO_UNINSTALL}${DO_RESET_PWD}" in *1*) AUTO_DEPS=0 ;; esac

  if [ "$DO_STATUS" = "1" ]; then do_status; exit 0; fi
  if [ "$DO_RESET_PWD" = "1" ]; then do_reset_password; exit 0; fi
  if [ "$DO_UNINSTALL" = "1" ]; then do_uninstall; exit 0; fi
  if [ "$DO_UPGRADE" = "1" ]; then do_upgrade; exit 0; fi

  require_root "$@"

  # 首屏人话说明
  printf '\n%s════════════════════════════════════════════════════════%s\n' "$C_CYAN" "$C_RESET" >&2
  printf '  %sWorkBuddy 自动签到管理面板 · 一键安装程序 v%s%s\n' "$C_BOLD" "$SCRIPT_VERSION" "$C_RESET" >&2
  printf '%s════════════════════════════════════════════════════════%s\n' "$C_CYAN" "$C_RESET" >&2
  printf '  装好之后你可以在浏览器里：\n' >&2
  printf '    · 短信验证码在线登录，零命令添加/续签国内版账号\n' >&2
  printf '    · 自动按北京时间定时签到、查看积分与连签、接收失败告警\n' >&2
  printf '  全程零容器直装（内存占用约 30 兆），大约耗时 20–40 秒。\n' >&2
  if [ "$ASSUME_YES" != "1" ] && [ ! -t 0 ]; then
    warn "当前不是交互终端，所有问题将自动采用默认值。"
  fi

  # 检测是否已安装：交互终端弹出直接菜单（直接调用动作函数，不走滞后标记）
  if [ -f "$INSTALL_DIR/install.conf" ] && [ "$ASSUME_YES" != "1" ] && [ -t 0 ]; then
    local choice
    choice="$(choose_menu "检测到目录 $INSTALL_DIR 已安装本面板，请选择操作：" \
      "升级到最新版（保留账号与配置）" \
      "重新配置端口或域名" \
      "查看当前运行状态" \
      "重置管理员密码" \
      "卸载本面板" \
      "退出")"
    case "$choice" in
      1) do_upgrade; exit 0 ;;
      2) info "进入重新配置流程..." ;;
      3) do_status; exit 0 ;;
      4) do_reset_password; exit 0 ;;
      5) do_uninstall; exit 0 ;;
      *) info "已退出。"; exit 0 ;;
    esac
  fi

  prefill_from_saved
  SERVICE_NAME="${SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  CADDY_MODE="${CADDY_MODE:-auto}"

  # 极简交互：默认只问 1–2 个决定访问方式的问题
  if [ "$ASSUME_YES" != "1" ] && [ -t 0 ]; then
    if [ "$DOMAIN_GIVEN" = "0" ]; then
      local ask_dom
      ask_dom="$(ask_text "要绑定域名自动配 HTTPS 吗？（不绑请直接回车，稍后用 IP:端口 访问）" "$DOMAIN")"
      if [ -n "$ask_dom" ]; then
        DOMAIN="$(clean_domain "$ask_dom")"
        validate_domain "$DOMAIN"
      else
        NO_DOMAIN=1
        DOMAIN=""
      fi
    fi
    if ask_yn "需要调整端口、安装目录或初始密码等高级选项吗？" "n" "0"; then
      local p_in d_in pwd_in
      d_in="$(ask_text "安装目录" "$INSTALL_DIR")"
      validate_abs_dir "$d_in"; INSTALL_DIR="$d_in"
      p_in="$(ask_text "面板监听端口（填 auto 自动挑空闲端口）" "${PANEL_PORT:-auto}")"
      validate_port "$p_in"; PANEL_PORT="$p_in"
      pwd_in="$(ask_text "自定义管理员密码（留空则自动生成随机强密码）" "")"
      if [ -n "$pwd_in" ]; then
        [ "${#pwd_in}" -ge 8 ] || die "密码长度不能少于 8 位。"
        INIT_PASSWORD="$pwd_in"
      fi
    fi
  fi

  # 补齐最终默认值
  if [ -z "$PANEL_PORT" ] || [ "$PANEL_PORT" = "auto" ]; then
    PANEL_PORT="$(pick_free_port "$DEFAULT_PORT")"
  else
    check_chosen_port "$PANEL_PORT"
  fi
  if [ "$BIND_ADDR_GIVEN" = "0" ] && [ -z "$BIND_ADDR" ]; then
    if [ -n "$DOMAIN" ]; then
      BIND_ADDR="127.0.0.1"
    else
      BIND_ADDR="0.0.0.0"
    fi
  fi

  # 若先前绑过域名且本次显式 --no-domain，则提前摘除旧反代块
  local prev_caddy_file="${SAVED_CADDY_FILE:-}"
  if [ "$NO_DOMAIN" = "1" ] && [ -n "$prev_caddy_file" ]; then
    remove_host_caddy_domain "$prev_caddy_file" "$SERVICE_NAME"
    CADDY_FILE=""
  fi

  # 域名与共享反代前置校验（fail-fast，动手前即拦截冲突）
  local detected_caddy=""
  if [ -n "$DOMAIN" ] && [ "$CADDY_MODE" != "none" ]; then
    check_domain_dns_matches "$DOMAIN"
    detected_caddy="$(detect_host_caddy_file || true)"
    if [ "$CADDY_MODE" = "host" ] && [ -z "$detected_caddy" ]; then
      die "指定了 --caddy-mode host，但本机未找到宿主 Caddy 配置文件。"
    fi
  fi

  check_system_resources
  ensure_dependencies
  sync_app_code
  setup_python_venv

  # 初始化或设定管理员密码
  local generated_pwd=""
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将初始化面板管理员密码"
  else
    if [ -n "$INIT_PASSWORD" ]; then
      (
        cd "$INSTALL_DIR/app"
        "$INSTALL_DIR/.venv/bin/python" -m panel.server \
          --data-dir "$INSTALL_DIR/data" \
          --engine-dir "$INSTALL_DIR/app/engine" \
          --init-password "$INIT_PASSWORD" >/dev/null
      )
      generated_pwd="$INIT_PASSWORD"
    else
      local init_out
      init_out="$(
        cd "$INSTALL_DIR/app"
        "$INSTALL_DIR/.venv/bin/python" -m panel.server \
          --data-dir "$INSTALL_DIR/data" \
          --engine-dir "$INSTALL_DIR/app/engine" \
          --init-if-empty
      )"
      case "$init_out" in
        INITIAL_PASSWORD=*) generated_pwd="${init_out#INITIAL_PASSWORD=}" ;;
      esac
    fi
  fi

  write_systemd_service
  verify_panel_health "$PANEL_PORT" || die "面板启动失败，请根据上方日志排查。"

  # 域名反代接线
  local access_url=""
  if [ -n "$DOMAIN" ]; then
    if [ "$CADDY_MODE" != "none" ] && [ -n "$detected_caddy" ]; then
      apply_host_caddy_domain "$detected_caddy" "$DOMAIN" "$PANEL_PORT"
      access_url="https://${DOMAIN}"
    else
      access_url="http://127.0.0.1:${PANEL_PORT}（请完成域名反代后访问 https://${DOMAIN}）"
      print_manual_nginx_snippet "$DOMAIN" "$PANEL_PORT"
    fi
  else
    local pub_ip
    pub_ip="$(get_public_ip)"
    if [ "$BIND_ADDR" = "127.0.0.1" ]; then
      access_url="http://127.0.0.1:${PANEL_PORT}"
    elif [ -n "$pub_ip" ]; then
      access_url="http://${pub_ip}:${PANEL_PORT}"
    else
      access_url="http://<服务器公网IP>:${PANEL_PORT}"
    fi
  fi

  save_state_file

  # 收尾页：最醒目突出下一步，详细信息放在下方
  printf '\n%s════════════════════════════════════════════════════════%s\n' "$C_GREEN" "$C_RESET"
  printf '  %s安装完成！下一步：打开浏览器登录并添加你的国内版账号%s\n' "$C_BOLD" "$C_RESET"
  printf '%s════════════════════════════════════════════════════════%s\n' "$C_GREEN" "$C_RESET"
  printf '  面板地址：%s%s%s\n' "$C_CYAN" "$access_url" "$C_RESET"
  if [ -n "$generated_pwd" ]; then
    printf '  初始密码：%s%s%s（请妥善保存，登录后可在「推送与系统」中修改）\n' "$C_BOLD" "$generated_pwd" "$C_RESET"
  else
    printf '  管理员密码：沿用你此前设置好的密码（忘记可运行 --reset-password 重置）\n'
  fi
  printf '\n  进面板后的 3 步操作顺序：\n'
  printf '    1) 点「账号与凭据」→「短信验证码登录添加」，填入手机号收验证码即可接入；\n'
  printf '    2) 回「总览仪表盘」点「立即全流程签到」，确认积分与连签同步正常；\n'
  printf '    3) （推荐）在「推送与系统」里配一个通知渠道，默认“仅失败时推送”，平时零打扰。\n'

  if [ -z "$DOMAIN" ]; then
    local ssh_ip="${pub_ip:-<你的服务器IP>}"
    printf '\n  %s提示：若服务器防火墙未放行 %s 端口，可在自己电脑终端建一条加密隧道访问：%s\n' "$C_DIM" "$PANEL_PORT" "$C_RESET"
    printf '    ssh -N -L %s:127.0.0.1:%s root@%s\n' "$PANEL_PORT" "$PANEL_PORT" "$ssh_ip"
    printf '  %s（输完密码后窗口没有任何输出、看着像卡住是正常的，保持窗口别关，然后浏览器打开 http://127.0.0.1:%s；若平时用 SSH 别名登录，把 root@IP 换成你的别名即可。）%s\n' "$C_DIM" "$PANEL_PORT" "$C_RESET"
  fi

  printf '\n  ────────── 以下是常用运维命令，以后需要再查 ──────────\n'
  printf '  查看状态：bash %s/install.sh --status\n' "$INSTALL_DIR"
  printf '  原地升级：bash %s/install.sh --upgrade\n' "$INSTALL_DIR"
  printf '  重置密码：bash %s/install.sh --reset-password\n' "$INSTALL_DIR"
  printf '  安全卸载：bash %s/install.sh --uninstall\n' "$INSTALL_DIR"
  printf '  数据目录：%s/data（升级与默认卸载均不会删除此目录）\n\n' "$INSTALL_DIR"
}

main "$@"
