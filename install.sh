#!/usr/bin/env bash
# WorkBuddy 自动签到管理面板 · 新手友好交互式一键搭建与运维脚本
# 适用平台：Linux（Debian / Ubuntu / Rocky / Alma / CentOS / Fedora）
# 运行形态：零容器直装（独立虚拟环境 + 系统后台服务），装完输入 wbcheckin 随时呼出管理菜单

set -euo pipefail

SCRIPT_VERSION="1.1.0"
APP_REPO_DEFAULT="yys9253462-gif/workbuddy-checkin-panel"
APP_REF_DEFAULT="main"
DEFAULT_INSTALL_DIR="/opt/workbuddy-checkin-panel"
DEFAULT_SERVICE_NAME="workbuddy-checkin-panel"
DEFAULT_PORT="8765"
SHORTCUT_BIN="/usr/local/bin/wbcheckin"

# 颜色定义（非终端输出时自动关闭）
if [ -t 2 ]; then
  C_RESET=$'\033[0m'
  C_BOLD=$'\033[1m'
  C_DIM=$'\033[2m'
  C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'
  C_RED=$'\033[31m'
  C_CYAN=$'\033[36m'
  C_BLUE=$'\033[34m'
else
  C_RESET=""; C_BOLD=""; C_DIM=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_CYAN=""; C_BLUE=""
fi

# 提示输出统一走 stderr，避免污染交互选择函数的 stdout 返回值
info() { printf '  %s▸%s %s\n' "$C_CYAN" "$C_RESET" "$*" >&2; }
ok()   { printf '  %s✓%s %s\n' "$C_GREEN" "$C_RESET" "$*" >&2; }
warn() { printf '  %s!%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
err()  { printf '  %s×%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()  { err "$*"; exit 1; }

# 自我定位（变量必须在定位逻辑之前声明，避免覆盖）
INSTALL_DIR_SELF=""
SELF_PATH=""
SELF_NAME="$(basename "${0:-}")"
case "$SELF_NAME" in
  bash|sh|dash|ash|zsh|ksh|"") SELF_NAME="install.sh" ;;
esac
if [ -n "${0:-}" ] && [ -f "$0" ]; then
  _resolved_self="$0"
  if command -v readlink >/dev/null 2>&1; then
    _resolved_self="$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")"
  fi
  SELF_PATH="$(cd "$(dirname "$_resolved_self")" && pwd)/$(basename "$_resolved_self")"
  _self_dir="$(dirname "$SELF_PATH")"
  if [ -f "$_self_dir/install.conf" ]; then
    INSTALL_DIR_SELF="$_self_dir"
  fi
fi

# 交互终端探测（兼容管道启动场景安全接回 /dev/tty）
TTY_FD_OK=0
has_tty() {
  if [ -t 0 ]; then
    return 0
  fi
  if [ "$TTY_FD_OK" = "1" ]; then
    return 0
  fi
  return 1
}

init_tty_if_piped() {
  if [ "$ASSUME_YES" = "1" ] || [ -t 0 ]; then
    return 0
  fi
  # 用真实尝试打开控制终端判断，不盲信 [ -c /dev/tty ]
  if (exec 3</dev/tty) 2>/dev/null; then
    exec 3</dev/tty
    TTY_FD_OK=1
  fi
}

read_line_tty() {
  local __var="$1" __val=""
  if [ -t 0 ]; then
    IFS= read -r __val || return 1
  elif [ "$TTY_FD_OK" = "1" ]; then
    IFS= read -r -u 3 __val || return 1
  else
    return 1
  fi
  printf -v "$__var" '%s' "$__val"
  return 0
}

# 运行参数与显式传参标记
ASSUME_YES=0
DRY_RUN=0
AUTO_DEPS=1
SKIP_DNS_CHECK=0
PURGE_DATA=0
FORCE_MENU=0
CLI_INSTALL_DIRECT=0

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

# 共享反向代理修改中断保护状态
CADDY_FILE=""
CADDY_BACKUP=""
CADDY_BACKED_UP=0

on_signal() {
  printf '\n' >&2
  warn "收到中断信号，正在检查是否需要还原配置..."
  if [ "$CADDY_BACKED_UP" = "1" ] && [ -n "$CADDY_BACKUP" ] && [ -f "$CADDY_BACKUP" ] && [ -n "$CADDY_FILE" ]; then
    cp "$CADDY_BACKUP" "$CADDY_FILE" 2>/dev/null || true
    if command -v caddy >/dev/null 2>&1; then
      caddy validate --config "$CADDY_FILE" >/dev/null 2>&1 && systemctl reload caddy >/dev/null 2>&1 || true
    fi
    ok "已将共享反向代理配置还原到修改前状态"
  fi
  warn "若刚才已经运行到写入目录或启动服务步骤，可能存在部分文件；直接重新运行菜单脚本即可接续。"
  exit 130
}
trap on_signal INT TERM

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
  local best="" best_d=999 cand
  for cand in help yes dry-run menu status upgrade uninstall reset-password dir service-name port bind domain no-domain caddy-mode password repo ref source-dir skip-dns-check no-deps purge; do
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
WorkBuddy 自动签到管理面板 · 新手交互式一键搭建与运维脚本 v${SCRIPT_VERSION}

最简用法（推荐新手）：
  bash ${SELF_NAME}          直接打开中文交互式搭建 / 管理大菜单
  wbcheckin                  安装完成后在任意目录输入即可打开管理菜单

快捷运维命令：
  --menu                   强制打开交互式管理菜单
  --status                 查看运行状态、监听端口、访问地址与近期日志（只读）
  --upgrade                原地升级程序并做健康门禁校验（失败自动回滚）
  --uninstall              停止并移除后台服务与反代配置（默认保留数据）
  --purge                  配合 --uninstall 使用，连同账号与历史日志一并清空
  --reset-password [密码]  重置网页管理员密码（留空则自动生成随机强密码）
  --help                   显示本帮助说明

非交互全自动参数（批量部署 / 自动化测试用）：
  -y, --yes                跳过所有提问，采用默认值或命令行参数直接安装
  --dry-run                仅预演全部步骤，不修改系统与文件
  --dir <路径>             安装目录（默认：${DEFAULT_INSTALL_DIR}）
  --service-name <名称>    系统服务名（默认：${DEFAULT_SERVICE_NAME}）
  --port <端口|auto>       监听端口，auto 自动避让已占用端口（默认：${DEFAULT_PORT}）
  --bind <地址>            监听网卡地址（默认：绑域名用 127.0.0.1，否则 0.0.0.0）
  --domain <域名>          绑定域名并自动配置 HTTPS 反向代理（复用宿主 Caddy）
  --no-domain              不绑定域名（重跑时自动摘除旧域名反代块）
  --caddy-mode <模式>      反向代理模式：auto（自动探测）/ host（宿主 Caddy）/ none
  --password <密码>        指定初始管理员密码（至少 8 位）
  --source-dir <路径>      从本机已有源码目录直接安装（离线或测试专用）
  --repo <仓库>            源码仓库（默认：${APP_REPO_DEFAULT}）
  --ref <分支或标签>       源码分支或标签（默认：${APP_REF_DEFAULT}）
  --skip-dns-check         跳过域名解析归属校验（套 CDN 回源时使用）
  --no-deps                禁止自动安装系统依赖，仅提示缺失项
EOF
}

# 交互提问函数（支持中文输入，区分 EOF，提示全走 stderr）
ask_text() {
  local prompt="$1" def="$2" ans=""
  if [ "$ASSUME_YES" = "1" ] || ! has_tty; then
    printf '%s' "$def"
    return 0
  fi
  if [ -n "$def" ]; then
    printf '  %s [%s]: ' "$prompt" "$def" >&2
  else
    printf '  %s: ' "$prompt" >&2
  fi
  if ! read_line_tty ans; then
    warn "未检测到键盘输入，自动采用默认值：${def:-空}"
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
  if ! has_tty; then
    if [ "$is_confirm" = "1" ]; then
      warn "非交互终端无法确认敏感操作，已默认取消。"
      return 1
    fi
    [ "$def" = "y" ] && return 0 || return 1
  fi
  while true; do
    printf '  %s %s: ' "$prompt" "$hint" >&2
    if ! read_line_tty ans; then
      if [ "$is_confirm" = "1" ]; then
        warn "输入已结束，确认操作按取消处理。"
        return 1
      fi
      [ "$def" = "y" ] && return 0 || return 1
    fi
    ans="$(printf '%s' "$ans" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    if [ -z "$ans" ]; then
      [ "$def" = "y" ] && return 0 || return 1
    fi
    case "$ans" in
      y|Y|yes|YES|Yes|true|1|是|是的|好|好的|对|要|嗯|可以|行|确定) return 0 ;;
      n|N|no|NO|No|false|0|否|不|不要|不用|不是|取消) return 1 ;;
      *) warn "没看懂「$ans」—— 请输入 y（是）或 n（否），直接按回车使用默认值。" ;;
    esac
  done
}

pause_menu() {
  if ! has_tty || [ "$ASSUME_YES" = "1" ]; then
    return 0
  fi
  local _dummy=""
  printf '\n  %s按回车键返回主菜单...%s' "$C_DIM" "$C_RESET" >&2
  read_line_tty _dummy || true
}

# 参数合法性校验（尽早拦截，绝不生成坏配置）
validate_port() {
  local p="$1"
  if [ "$p" = "auto" ]; then return 0; fi
  if ! [[ "$p" =~ ^[0-9]+$ ]] || [ "$p" -lt 1024 ] || [ "$p" -gt 65535 ]; then
    die "端口无效「$p」：请填 1024 到 65535 之间的整数，或填 auto 自动分配空闲端口。"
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
    *) die "安装目录必须是绝对路径（以 / 开头），当前值：$d" ;;
  esac
  if [ "$d" = "/" ] || [ "$d" = "/opt" ] || [ "$d" = "/etc" ] || [ "$d" = "/usr" ] || [ "$d" = "/var" ]; then
    die "为保护系统安全，不能直接使用系统关键目录：$d"
  fi
}

clean_domain() {
  printf '%s' "$1" | sed -E 's|^[[:space:]]*https?://||i; s|/.*$||; s|:[0-9]+$||; s|[[:space:]]*$||' | tr '[:upper:]' '[:lower:]'
}

validate_domain() {
  local d="$1"
  [ -z "$d" ] && return 0
  if ! [[ "$d" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]; then
    die "域名格式无效「$d」：请填写标准域名（例如 checkin.example.com）。"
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

# 安全白名单解析状态文件（绝不 source，免疫代码注入）
load_state_file() {
  local conf="$1" valid_keys=0 total_lines=0 line k v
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
    warn "状态文件 $conf 存在内容但缺少有效字段，可能已被手工损坏。"
    return 1
  fi
  return 0
}

need_state() {
  local conf="$INSTALL_DIR/install.conf"
  if [ ! -d "$INSTALL_DIR" ]; then
    die "目录 $INSTALL_DIR 不存在，这台服务器尚未安装本面板。请直接运行：bash ${SELF_NAME}"
  fi
  if [ ! -r "$INSTALL_DIR" ]; then
    die "没有权限读取目录 $INSTALL_DIR，请用管理员权限运行：$(need_root_msg "$SELF_NAME") --dir $INSTALL_DIR --status"
  fi
  if [ ! -f "$conf" ]; then
    die "目录 $INSTALL_DIR 存在但缺少 install.conf，多半是上次安装中途中断；请直接重跑安装脚本接续。"
  fi
  if [ ! -r "$conf" ]; then
    die "没有权限读取状态文件 $conf，请使用管理员权限执行。"
  fi
  load_state_file "$conf" || die "无法解析状态文件 $conf。"
}

save_state_file() {
  local conf="$INSTALL_DIR/install.conf"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将写入状态文件 $conf，保存脚本副本并注册快捷命令 wbcheckin"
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
  # 默认服务实例安装时注册全局快捷命令 wbcheckin，测试隔离实例不覆盖默认命令
  if [ "$SERVICE_NAME" = "$DEFAULT_SERVICE_NAME" ] && [ -f "$INSTALL_DIR/install.sh" ] && [ -d "/usr/local/bin" ]; then
    ln -sf "$INSTALL_DIR/install.sh" "$SHORTCUT_BIN"
  fi
}

# 端口探测、冲突避让与本机防火墙放行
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
    if [ "$p" -ge "$s" ] && [ "$p" -le "$e" ]; then return 0; fi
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
      if port_is_owned_by_self "$p"; then printf '%s' "$p"; return 0; fi
      continue
    fi
    if [ -n "$ranges" ] && port_in_ranges "$p" "$ranges"; then continue; fi
    printf '%s' "$p"
    return 0
  done
  die "未能找到空闲端口，请通过 --port 手工指定。"
}

check_chosen_port() {
  local p="$1" used ranges
  used="$(collect_used_ports)"
  ranges="$(collect_reserved_ranges)"
  if printf '%s\n' "$used" | grep -qx "$p"; then
    if ! port_is_owned_by_self "$p"; then
      die "端口 $p 已被其他程序占用，建议改用 auto 自动分配空闲端口。"
    fi
  fi
  if [ -n "$ranges" ] && port_in_ranges "$p" "$ranges"; then
    die "端口 $p 落在系统防火墙转发占用区间内，请换用其他端口。"
  fi
}

open_local_firewall_port() {
  local p="$1"
  if [ "$BIND_ADDR" = "127.0.0.1" ] || [ "$BIND_ADDR" = "::1" ]; then
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 若本机启用了 ufw / firewalld，将自动放行 TCP ${p} 端口"
    return 0
  fi
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "Status: active"; then
    if ufw allow "${p}/tcp" comment "workbuddy-checkin-panel" >/dev/null 2>&1; then
      ok "已自动在系统防火墙（ufw）放行 TCP ${p} 端口"
    fi
  elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    if firewall-cmd --permanent --add-port="${p}/tcp" >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1; then
      ok "已自动在系统防火墙（firewalld）放行 TCP ${p} 端口"
    fi
  fi
}

# 系统信息与依赖自动补齐
get_os_pretty() {
  if [ -f /etc/os-release ]; then
    awk -F= '/^PRETTY_NAME=/{gsub(/"/,"",$2); print $2; exit}' /etc/os-release
  else
    uname -sr
  fi
}

get_mem_summary() {
  local kb
  kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)"
  if [[ "$kb" =~ ^[0-9]+$ ]] && [ "$kb" -gt 0 ]; then
    awk -v k="$kb" 'BEGIN{printf "%.1fG", k/1048576}'
  else
    printf '未知'
  fi
}

get_public_ip() {
  local u ip=""
  for u in https://api.ipify.org https://ifconfig.me/ip https://ipv4.icanhazip.com; do
    ip="$(curl -s --max-time 5 "$u" 2>/dev/null | tr -d '[:space:]' || true)"
    case "$ip" in
      *[!0-9.]*|"") ip="" ;;
      *) printf '%s' "$ip"; return 0 ;;
    esac
  done
  printf ''
}

check_system_resources() {
  local mem_kb avail_mb
  mem_kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || true)"
  if [[ "$mem_kb" =~ ^[0-9]+$ ]] && [ "$mem_kb" -lt 400000 ]; then
    warn "当前服务器内存低于 400 兆，建议添加少量虚拟内存（swap）以保证长期稳定。"
  fi
  avail_mb="$(df -Pm / 2>/dev/null | awk 'NR==2{print $4}' || true)"
  if [[ "$avail_mb" =~ ^[0-9]+$ ]] && [ "$avail_mb" -lt 512 ]; then
    warn "根分区可用磁盘不足 512 兆（当前 ${avail_mb} 兆），请留意清理空间。"
  fi
}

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
    die "当前系统不支持 systemd 后台服务管理，无法完成托管安装。"
  fi
  if [ "$need_curl" = "0" ] && [ "$need_py" = "0" ] && [ "$need_git" = "0" ]; then
    ok "系统基础环境齐全（$(python3 --version 2>&1)）"
    return 0
  fi
  if [ "$AUTO_DEPS" = "0" ]; then
    die "缺少必要依赖（python3 >= 3.10 / python3-venv / curl），因指定了 --no-deps 已停止。"
  fi

  local pm
  pm="$(detect_pkg_mgr)"
  info "正在自动安装系统缺失的运行组件（使用 $pm）..."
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
      die "无法识别当前系统包管理器，请先手动安装 python3（3.10 及以上）、python3-venv 与 curl。"
      ;;
  esac

  command -v curl >/dev/null 2>&1 || die "自动安装 curl 失败，请检查软件源后重试。"
  python_ready || die "Python 3.10+ 或 venv 环境仍不可用（当前：$(python3 --version 2>&1 || echo 未安装)）。"
  ok "缺失组件已自动补齐并通过核验（$(python3 --version 2>&1)）"
}

# 共享宿主 Caddy 安全接入（带冲突拦截、备份、校验、回滚与中断保护）
detect_host_caddy_file() {
  if ! command -v caddy >/dev/null 2>&1; then return 1; fi
  local f
  for f in /etc/caddy/Caddyfile /usr/local/etc/caddy/Caddyfile; do
    if [ -f "$f" ]; then printf '%s' "$f"; return 0; fi
  done
  return 1
}

check_domain_dns_matches() {
  local dom="$1" pub_ip resolved
  [ "$SKIP_DNS_CHECK" = "1" ] && return 0
  pub_ip="$(get_public_ip)"
  [ -z "$pub_ip" ] && { warn "未能探测本机公网地址，跳过解析归属校验。"; return 0; }
  resolved="$(getent ahostsv4 "$dom" 2>/dev/null | awk '{print $1}' | sort -u || true)"
  if [ -z "$resolved" ]; then
    die "域名 $dom 还未查到解析记录。请先在域名商添加一条 A 记录指向 ${pub_ip}，或追加 --skip-dns-check 跳过检查。"
  fi
  if ! printf '%s\n' "$resolved" | grep -qx "$pub_ip"; then
    die "域名 $dom 当前指向（$(printf '%s' "$resolved" | tr '\n' ' ')），不是本机公网地址 ${pub_ip}。若开了 CDN 代理回源，请用 --skip-dns-check 跳过校验。"
  fi
  ok "域名解析核验通过：${dom} → ${pub_ip}"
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

  local stripped_tmp
  stripped_tmp="$(mktemp)"
  cp "$cfg" "$stripped_tmp"
  strip_caddy_managed_block "$stripped_tmp" "$marker"
  if grep -Eq "^[[:space:]]*(https?://)?${dom}([[:space:],{]|$)" "$stripped_tmp"; then
    rm -f "$stripped_tmp"
    die "域名 ${dom} 在 ${cfg} 中已被其他站点占用，为保护现有网站已中止修改。"
  fi
  rm -f "$stripped_tmp"

  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将备份 ${cfg}，写入 ${dom} → 127.0.0.1:${port} 站点块并校验重载 Caddy"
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
    die "Caddy 配置校验失败，已自动回滚到修改前状态，原站点不受任何影响。"
  fi
  if ! systemctl reload caddy >/dev/null 2>&1; then
    cp "$CADDY_BACKUP" "$cfg"
    systemctl reload caddy >/dev/null 2>&1 || true
    CADDY_BACKED_UP=0
    die "Caddy 重载失败，已自动回滚到修改前备份。"
  fi
  CADDY_BACKED_UP=0
  prune_own_caddy_backups "$cfg"
  ok "已安全接入本机 Caddy，自动签发加密证书：https://${dom}"
}

remove_host_caddy_domain() {
  local cfg="$1" marker="$2"
  [ -n "$cfg" ] && [ -f "$cfg" ] || return 0
  grep -q "# >>> ${marker} managed block" "$cfg" 2>/dev/null || return 0
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将从 ${cfg} 摘除 ${marker} 域名配置块并重载 Caddy"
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
    ok "已从本机 Caddy 干净摘除域名反代配置并重载"
  else
    cp "$CADDY_BACKUP" "$cfg"
    systemctl reload caddy >/dev/null 2>&1 || true
    CADDY_BACKED_UP=0
    warn "摘除域名块后重载失败，已还原备份，请检查 ${cfg}"
  fi
}

print_manual_nginx_snippet() {
  local dom="$1" port="$2"
  cat >&2 <<EOF

  ${C_YELLOW}这台服务器未检测到可自动接管的本机 Caddy，可把下面片段粘贴到你的 Nginx 站点配置里：${C_RESET}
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

# 多源拉取与编译门禁（保留 data/ 目录不动）
sync_app_code() {
  local target_app="$INSTALL_DIR/app"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将同步程序源码到 ${target_app}（完整保留 ${INSTALL_DIR}/data）"
    return 0
  fi
  mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/data"
  chmod 700 "$INSTALL_DIR/data"

  local stage
  stage="$(mktemp -d)"
  if [ -n "$SOURCE_DIR" ]; then
    [ -d "$SOURCE_DIR/panel" ] && [ -f "$SOURCE_DIR/engine/workbuddy_daily.py" ] || {
      rm -rf "$stage"
      die "本地源码目录不完整：${SOURCE_DIR}"
    }
    cp -a "$SOURCE_DIR/panel" "$stage/panel"
    cp -a "$SOURCE_DIR/engine" "$stage/engine"
    cp -a "$SOURCE_DIR/requirements.txt" "$stage/requirements.txt"
    [ -f "$SOURCE_DIR/LICENSE" ] && cp -a "$SOURCE_DIR/LICENSE" "$stage/LICENSE"
    [ -f "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" ] && cp -a "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"
  else
    info "正在拉取程序源码（仓库 ${APP_REPO}，分支 ${APP_REF}）..."
    local cloned=0
    if command -v git >/dev/null 2>&1; then
      if git clone --depth 1 -b "$APP_REF" "https://github.com/${APP_REPO}.git" "$stage/repo" >/dev/null 2>&1; then
        cloned=1
      fi
    fi
    if [ "$cloned" = "0" ]; then
      local zip_url="https://codeload.github.com/${APP_REPO}/zip/refs/heads/${APP_REF}"
      if ! curl -fsSL --proto '=https' --tlsv1.2 --max-time 45 "$zip_url" -o "$stage/src.zip"; then
        rm -rf "$stage"
        die "拉取源码失败，请确认服务器可以访问 GitHub，或下载离线源码后通过 --source-dir 指定目录安装。"
      fi
      python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$stage/src.zip" "$stage/unzipped"
      local top_dir
      top_dir="$(find "$stage/unzipped" -maxdepth 1 -mindepth 1 -type d | head -1)"
      [ -n "$top_dir" ] || { rm -rf "$stage"; die "源码压缩包解包异常。"; }
      mv "$top_dir" "$stage/repo"
    fi
    [ -f "$stage/repo/panel/server.py" ] && [ -f "$stage/repo/engine/workbuddy_daily.py" ] || {
      rm -rf "$stage"
      die "拉取到的源码缺少核心文件，已中止安装。"
    }
    mv "$stage/repo/panel" "$stage/panel"
    mv "$stage/repo/engine" "$stage/engine"
    mv "$stage/repo/requirements.txt" "$stage/requirements.txt"
    [ -f "$stage/repo/LICENSE" ] && mv "$stage/repo/LICENSE" "$stage/LICENSE"
    [ -f "$stage/repo/THIRD_PARTY_NOTICES.md" ] && mv "$stage/repo/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"
  fi

  python3 -m py_compile "$stage/panel/server.py" "$stage/panel/storage.py" "$stage/panel/runner.py" "$stage/engine/workbuddy_daily.py" || {
    rm -rf "$stage"
    die "程序语法门禁检查未通过，已拒绝写入。"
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
  ok "程序代码已同步并完成语法核验"
}

setup_python_venv() {
  local venv_dir="$INSTALL_DIR/.venv"
  local req_file="$INSTALL_DIR/app/requirements.txt"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将创建隔离运行环境 ${venv_dir} 并安装唯一依赖 requests"
    return 0
  fi
  if [ ! -x "$venv_dir/bin/python" ]; then
    info "正在创建独立运行环境（仅安装 1 个轻量依赖，通常 5 秒内完成）..."
    python3 -m venv "$venv_dir"
  fi
  "$venv_dir/bin/pip" install --disable-pip-version-check -q -r "$req_file" || {
    warn "官方源较慢，自动切换国内清华镜像源继续安装..."
    "$venv_dir/bin/pip" install --disable-pip-version-check -q -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$req_file" || \
      die "安装基础网络库 requests 失败，请检查服务器网络连通性。"
  }
  "$venv_dir/bin/python" -c "import requests" >/dev/null 2>&1 || die "运行环境依赖自检失败。"
  ok "独立运行环境就绪"
}

write_systemd_service() {
  local unit_file="/etc/systemd/system/${SERVICE_NAME}.service"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将注册后台服务 ${unit_file}（监听 ${BIND_ADDR}:${PANEL_PORT}）并设为开机自启"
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
TimeoutStopSec=15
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
    info "[预演] 将检测 http://127.0.0.1:${port}/api/health 核验服务存活"
    return 0
  fi
  for i in 1 2 3 4 5 6 7 8 9 10; do
    body="$(curl -fsS --max-time 3 "http://127.0.0.1:${port}/api/health" 2>/dev/null || true)"
    if printf '%s' "$body" | grep -q '"service": *"workbuddy-checkin-panel"' && printf '%s' "$body" | grep -q '"ok": *true'; then
      ok "面板健康接口核验通过（本地监听端口 ${port}）"
      return 0
    fi
    sleep 1
  done
  err "面板未能通过健康接口核验，最近服务日志如下："
  journalctl -u "${SERVICE_NAME}" -n 20 --no-pager >&2 || true
  return 1
}

# ---------------- 核心安装执行器 ----------------

execute_install_pipeline() {
  require_root "$@"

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

  local prev_caddy_file="${SAVED_CADDY_FILE:-}"
  if [ "$NO_DOMAIN" = "1" ] && [ -n "$prev_caddy_file" ]; then
    remove_host_caddy_domain "$prev_caddy_file" "$SERVICE_NAME"
    CADDY_FILE=""
  fi

  local detected_caddy=""
  if [ -n "$DOMAIN" ] && [ "$CADDY_MODE" != "none" ]; then
    check_domain_dns_matches "$DOMAIN"
    detected_caddy="$(detect_host_caddy_file || true)"
    if [ "$CADDY_MODE" = "host" ] && [ -z "$detected_caddy" ]; then
      die "指定了 --caddy-mode host，但本机未找到 Caddy 配置文件。"
    fi
  fi

  check_system_resources
  ensure_dependencies
  sync_app_code
  setup_python_venv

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
  verify_panel_health "$PANEL_PORT" || die "面板启动失败，请查看上方日志定位原因。"
  open_local_firewall_port "$PANEL_PORT"

  local pub_ip access_url
  pub_ip="$(get_public_ip)"
  if [ -n "$DOMAIN" ]; then
    if [ "$CADDY_MODE" != "none" ] && [ -n "$detected_caddy" ]; then
      apply_host_caddy_domain "$detected_caddy" "$DOMAIN" "$PANEL_PORT"
      access_url="https://${DOMAIN}"
    else
      access_url="http://127.0.0.1:${PANEL_PORT}（配好反向代理后访问 https://${DOMAIN}）"
      print_manual_nginx_snippet "$DOMAIN" "$PANEL_PORT"
    fi
  else
    if [ "$BIND_ADDR" = "127.0.0.1" ]; then
      access_url="http://127.0.0.1:${PANEL_PORT}"
    elif [ -n "$pub_ip" ]; then
      access_url="http://${pub_ip}:${PANEL_PORT}"
    else
      access_url="http://<你的服务器公网IP>:${PANEL_PORT}"
    fi
  fi

  save_state_file

  printf '\n%s╔══════════════════════════════════════════════════════════╗%s\n' "$C_GREEN" "$C_RESET"
  printf '%s║  安装完成！打开浏览器登录面板，30 秒完成首次签到接入      ║%s\n' "$C_GREEN" "$C_RESET"
  printf '%s╚══════════════════════════════════════════════════════════╝%s\n' "$C_GREEN" "$C_RESET"
  printf '  面板访问地址：%s%s%s\n' "$C_CYAN" "$access_url" "$C_RESET"
  if [ -n "$generated_pwd" ]; then
    printf '  初始登录密码：%s%s%s（登录后可在「推送与系统」中自行修改）\n' "$C_BOLD" "$generated_pwd" "$C_RESET"
  else
    printf '  管理员密码  ：沿用你此前设置好的密码（忘记可在菜单里选「重置密码」）\n'
  fi

  printf '\n  %s进面板后只要做 3 件事：%s\n' "$C_BOLD" "$C_RESET"
  printf '    1) 点左侧「账号与凭据」→「短信验证码登录添加」，输入国内手机号收验证码即可接入；\n'
  printf '    2) 回「总览仪表盘」点「立即全流程签到」，确认积分与连签正常更新；\n'
  printf '    3) （强烈建议）进「推送与系统」配一个常用通知通道，默认“仅失败时推送”，平时零打扰。\n'

  if [ -z "$DOMAIN" ]; then
    local ssh_ip="${pub_ip:-<你的服务器IP>}"
    printf '\n  %s新手打不开网页排查提示：%s\n' "$C_YELLOW" "$C_RESET"
    printf '    · 如果你用的是阿里云 / 腾讯云 / AWS / 华为云，请在云厂商控制台【安全组】放行 TCP 端口 %s。\n' "$PANEL_PORT"
    printf '    · 如果不想开放公网端口，可在自己电脑终端运行下面加密隧道命令：\n'
    printf '        ssh -N -L %s:127.0.0.1:%s root@%s\n' "$PANEL_PORT" "$PANEL_PORT" "$ssh_ip"
    printf '      %s（输完密码后窗口没有任何输出、看着像卡住是正常的，别关窗口，直接浏览器打开 http://127.0.0.1:%s；用别名登录的把 root@IP 换成别名即可。）%s\n' "$C_DIM" "$PANEL_PORT" "$C_RESET"
  fi

  printf '\n  ────────── 日常管理入口（以后随时都能用） ──────────\n'
  if [ "$SERVICE_NAME" = "$DEFAULT_SERVICE_NAME" ] && [ -L "$SHORTCUT_BIN" ]; then
    printf '  呼出交互管理菜单：%swbcheckin%s\n' "$C_BOLD" "$C_RESET"
  else
    printf '  呼出交互管理菜单：bash %s/install.sh\n' "$INSTALL_DIR"
  fi
  printf '  账号与数据目录  ：%s/data（升级与默认卸载均保留不删）\n\n' "$INSTALL_DIR"
}

# ---------------- 各项运维动作函数 ----------------

do_env_check() {
  printf '\n  %s服务器环境自检结果%s\n' "$C_BOLD" "$C_RESET" >&2
  printf '  操作系统    ：%s\n' "$(get_os_pretty)" >&2
  printf '  内存 / 磁盘 ：%s / 根分区剩余 %s\n' "$(get_mem_summary)" "$(df -Ph / 2>/dev/null | awk 'NR==2{print $4}')" >&2
  local pub
  pub="$(get_public_ip)"
  printf '  公网 IP     ：%s\n' "${pub:-未能自动获取}" >&2
  if python_ready; then
    ok "Python 环境：$(python3 --version 2>&1)（支持独立虚拟环境）"
  else
    warn "Python 环境：未满足 3.10+ 或缺少 venv（选择安装时会自动帮你补装）"
  fi
  if command -v systemctl >/dev/null 2>&1; then
    ok "后台服务托管：systemd 可用"
  else
    err "后台服务托管：未检测到 systemd"
  fi
  local c_cfg
  c_cfg="$(detect_host_caddy_file || true)"
  if [ -n "$c_cfg" ]; then
    ok "网页反向代理：检测到宿主 Caddy（${c_cfg}），绑域名可自动签发加密证书"
  elif command -v nginx >/dev/null 2>&1; then
    info "网页反向代理：检测到 Nginx（绑域名时会为你生成现成反代片段）"
  else
    info "网页反向代理：未检测到 Caddy / Nginx（可直接用 IP:端口 或加密隧道访问）"
  fi
  local free_p
  free_p="$(pick_free_port "$DEFAULT_PORT")"
  ok "推荐空闲端口：${free_p}（已自动避开本机占用与转发区间）"
  if curl -fsS --max-time 6 -o /dev/null "https://api.github.com/repos/${APP_REPO}" 2>/dev/null; then
    ok "GitHub 连通性：正常可达"
  else
    warn "GitHub 连通性：直连超时或较慢，建议检查出网环境"
  fi
}

do_status() {
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  local bind="${SAVED_BIND:-0.0.0.0}"
  local dom="${SAVED_DOMAIN:-}"
  printf '\n  %sWorkBuddy 自动签到管理面板 · 当前运行状态%s\n' "$C_BOLD" "$C_RESET"
  printf '  安装目录：%s\n' "$INSTALL_DIR"
  printf '  系统服务：%s\n' "$svc"
  printf '  监听地址：%s:%s\n' "$bind" "$port"
  if [ -n "$dom" ]; then
    printf '  绑定域名：https://%s\n' "$dom"
  else
    local pub
    pub="$(get_public_ip)"
    if [ "$bind" = "0.0.0.0" ] && [ -n "$pub" ]; then
      printf '  访问地址：http://%s:%s\n' "$pub" "$port"
    else
      printf '  访问地址：http://127.0.0.1:%s（可通过 SSH 隧道转发）\n' "$port"
    fi
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    ok "后台服务状态：运行中"
  else
    err "后台服务状态：未运行（在菜单中选「启动 / 重启服务」即可拉起）"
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
    ok "核心程序完整（签到引擎 ${eng_ver}）"
  else
    err "核心文件缺失，请在菜单中执行一键升级修复"
  fi
  if command -v journalctl >/dev/null 2>&1; then
    printf '\n  最近 8 条后台日志：\n'
    journalctl -u "$svc" -n 8 --no-pager 2>/dev/null | sed 's/^/    /' || true
  fi
}

do_live_logs() {
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  info "正在打开 ${svc} 实时后台日志（按 Ctrl+C 即可退出日志返回菜单）..."
  trap '' INT
  journalctl -u "$svc" -f -n 40 --no-pager || true
  trap on_signal INT TERM
}

do_restart_service() {
  require_root
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  info "正在启动 / 重启服务 ${svc}..."
  systemctl restart "$svc"
  verify_panel_health "$port" || err "重启后健康探针未通过，请查看日志。"
}

do_stop_service() {
  require_root
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  info "正在停止服务 ${svc}..."
  systemctl stop "$svc"
  ok "服务 ${svc} 已停止（定时签到将同步暂停，随时可在菜单重新启动）"
}

do_backup_data() {
  require_root
  need_state
  local ts out_file
  ts="$(date '+%Y%m%d-%H%M%S')"
  out_file="/root/wb-checkin-backup-${ts}.tar.gz"
  if [ ! -d "$INSTALL_DIR/data" ]; then
    err "数据目录 ${INSTALL_DIR}/data 不存在，无需备份。"
    return 1
  fi
  umask 077
  tar -czf "$out_file" -C "$INSTALL_DIR" data install.conf 2>/dev/null || tar -czf "$out_file" -C "$INSTALL_DIR" data
  chmod 600 "$out_file"
  ok "账号令牌库与配置已加密权限打包备份至：${out_file}（权限 600）"
  warn "备份包内含明文账号令牌，请妥善保管，切勿上传到公开网盘或仓库！"
}

do_reset_password() {
  require_root "--reset-password"
  need_state
  local new_pwd="$RESET_PWD_VAL"
  if [ -z "$new_pwd" ] && [ "$ASSUME_YES" != "1" ] && has_tty; then
    new_pwd="$(ask_text "请输入新的管理员密码（至少 8 位，直接回车自动生成随机强密码）" "")"
  fi
  if [ -z "$new_pwd" ]; then
    new_pwd="$(python3 -c 'import secrets; print(secrets.token_urlsafe(14))')"
  fi
  if [ "${#new_pwd}" -lt 8 ]; then
    err "密码长度不能少于 8 位，重置已取消。"
    return 1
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

  info "开始带健康门禁的原地升级（账号与日志目录 ${INSTALL_DIR}/data 完整保留）..."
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
      verify_panel_health "$PANEL_PORT" && ok "已自动回滚至上一版本并恢复服务" || err "回滚后服务仍异常，请查看日志"
    fi
    return 1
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
      return 0
    }
  fi

  info "正在停止并移除后台服务 ${svc}..."
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将停用并删除 ${unit_file}、移除程序与虚拟环境"
  else
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "$unit_file"
    systemctl daemon-reload
    if [ "$svc" = "$DEFAULT_SERVICE_NAME" ] && [ -L "$SHORTCUT_BIN" ]; then
      rm -f "$SHORTCUT_BIN"
    fi
    ok "已移除系统服务 ${svc}"
  fi

  if [ -n "$caddy_cfg" ]; then
    remove_host_caddy_domain "$caddy_cfg" "$svc"
  fi

  local remove_all="$PURGE_DATA"
  if [ "$remove_all" != "1" ] && [ "$ASSUME_YES" != "1" ] && has_tty; then
    if ask_yn "是否连同账号令牌库与历史日志（${INSTALL_DIR}/data）一并彻底清空？（不可恢复）" "n" "1"; then
      remove_all=1
    fi
  fi

  if [ "$DRY_RUN" = "1" ]; then
    if [ "$remove_all" = "1" ]; then
      info "[预演] 将彻底删除目录 ${INSTALL_DIR}"
    else
      info "[预演] 将保留数据目录 ${INSTALL_DIR}/data，仅删除程序与虚拟环境"
    fi
    return 0
  fi

  if [ "$remove_all" = "1" ]; then
    rm -rf "$INSTALL_DIR"
    ok "已彻底删除安装目录与全部数据：${INSTALL_DIR}"
  else
    rm -rf "$INSTALL_DIR/app" "$INSTALL_DIR/app.prev" "$INSTALL_DIR/.venv" "$INSTALL_DIR/install.conf" "$INSTALL_DIR/install.sh"
    ok "服务已安全卸载；你的账号与日志完好保留在：${INSTALL_DIR}/data"
    info "以后若想恢复，重新运行安装脚本选择同一目录，所有账号配置都会自动回来。"
  fi
}

# ---------------- 新手交互式主菜单（未安装向导 + 已安装运维台） ----------------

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

wizard_quick_install() {
  printf '\n  %s[一键极速安装]%s 无需域名，自动挑空闲端口、自动装环境并放行防火墙。\n\n' "$C_BOLD" "$C_RESET" >&2
  SERVICE_NAME="${SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  CADDY_MODE="none"
  NO_DOMAIN=1
  DOMAIN=""
  PANEL_PORT="auto"
  BIND_ADDR="0.0.0.0"
  BIND_ADDR_GIVEN=1
  execute_install_pipeline
}

wizard_domain_install() {
  printf '\n  %s[一键安装并绑定域名]%s 将自动检测域名解析并尝试复用本机 Caddy 签发免费加密证书。\n\n' "$C_BOLD" "$C_RESET" >&2
  local pub
  pub="$(get_public_ip)"
  if [ -n "$pub" ]; then
    info "本机公网地址为：${pub}（请先确认域名 A 记录已指向此地址）"
  fi
  local dom_in
  dom_in="$(ask_text "请输入要绑定的域名（例如 checkin.example.com）" "$DOMAIN")"
  dom_in="$(clean_domain "$dom_in")"
  if [ -z "$dom_in" ]; then
    warn "未填写域名，已返回主菜单。"
    return 0
  fi
  validate_domain "$dom_in"
  if ask_yn "这个域名是不是套了 CDN 代理（例如 Cloudflare 小黄云）？" "n" "0"; then
    SKIP_DNS_CHECK=1
  fi
  SERVICE_NAME="${SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  DOMAIN="$dom_in"
  NO_DOMAIN=0
  CADDY_MODE="auto"
  PANEL_PORT="${PANEL_PORT:-auto}"
  BIND_ADDR="127.0.0.1"
  BIND_ADDR_GIVEN=1
  execute_install_pipeline
}

wizard_custom_install() {
  printf '\n  %s[自定义高级安装 / 重新配置]%s 直接按回车可沿用方括号里的默认值。\n\n' "$C_BOLD" "$C_RESET" >&2
  prefill_from_saved
  SERVICE_NAME="${SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local d_in p_in dom_in pwd_in bind_in
  d_in="$(ask_text "安装目录" "$INSTALL_DIR")"
  validate_abs_dir "$d_in"; INSTALL_DIR="$d_in"
  p_in="$(ask_text "面板监听端口（填 auto 自动避让占用）" "${PANEL_PORT:-auto}")"
  validate_port "$p_in"; PANEL_PORT="$p_in"
  dom_in="$(ask_text "绑定域名（不绑请直接回车，输入 none 可解绑旧域名）" "$DOMAIN")"
  if [ "$dom_in" = "none" ] || [ -z "$dom_in" ]; then
    NO_DOMAIN=1
    DOMAIN=""
    CADDY_MODE="none"
    if ask_yn "允许用 公网IP:端口 直接打开面板吗？（选 n 则仅监听本机 127.0.0.1 走加密隧道）" "y" "0"; then
      BIND_ADDR="0.0.0.0"
    else
      BIND_ADDR="127.0.0.1"
    fi
    BIND_ADDR_GIVEN=1
  else
    DOMAIN="$(clean_domain "$dom_in")"
    validate_domain "$DOMAIN"
    NO_DOMAIN=0
    CADDY_MODE="auto"
    BIND_ADDR="127.0.0.1"
    BIND_ADDR_GIVEN=1
  fi
  pwd_in="$(ask_text "自定义管理员密码（至少 8 位，留空自动生成或沿用旧密码）" "")"
  if [ -n "$pwd_in" ]; then
    if [ "${#pwd_in}" -lt 8 ]; then
      err "密码不足 8 位，请重新进入配置。"
      return 1
    fi
    INIT_PASSWORD="$pwd_in"
  fi
  execute_install_pipeline
}

run_interactive_menu() {
  while true; do
    local is_installed=0
    if [ -f "$INSTALL_DIR/install.conf" ]; then
      is_installed=1
      SAVED_SERVICE_NAME=""; SAVED_PORT=""; SAVED_BIND=""; SAVED_DOMAIN=""; SAVED_CADDY_FILE=""
      load_state_file "$INSTALL_DIR/install.conf" || true
    fi

    printf '\n%s╔══════════════════════════════════════════════════════════╗%s\n' "$C_CYAN" "$C_RESET" >&2
    printf '%s║    WorkBuddy 自动签到管理面板 · 新手一键搭建管理菜单     ║%s\n' "$C_BOLD" "$C_RESET" >&2
    printf '%s║    国内版零容器直装 · 网页短信登录 · 北京时间自动签到    ║%s\n' "$C_DIM" "$C_RESET" >&2
    printf '%s╚══════════════════════════════════════════════════════════╝%s\n' "$C_CYAN" "$C_RESET" >&2

    if [ "$is_installed" = "0" ]; then
      printf '  当前状态：%s尚未安装%s ｜ 系统：%s ｜ 内存：%s\n' \
        "$C_YELLOW" "$C_RESET" "$(get_os_pretty)" "$(get_mem_summary)" >&2
      printf '  ────────────────────────────────────────────────────────\n' >&2
      printf '    %s1)%s 一键极速安装 %s（推荐新手 · 无需域名，自动挑端口开箱即用）%s\n' "$C_GREEN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s2)%s 一键安装并绑定域名 %s（自动接入本机反代配免费加密证书）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s3)%s 自定义高级安装 %s（自选端口、目录、公网/隧道模式、密码）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s4)%s 服务器环境自检 %s（检查系统、可用端口与网络连通性）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s0)%s 退出菜单\n' "$C_DIM" "$C_RESET" >&2
      printf '  ────────────────────────────────────────────────────────\n' >&2

      local pick=""
      printf '  请输入数字序号 [0-4]（直接回车选 1）: ' >&2
      if ! read_line_tty pick; then
        printf '\n' >&2
        info "未读取到输入，已退出菜单。"
        exit 0
      fi
      pick="$(printf '%s' "$pick" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
      [ -z "$pick" ] && pick="1"

      case "$pick" in
        1) wizard_quick_install; pause_menu ;;
        2) wizard_domain_install; pause_menu ;;
        3) wizard_custom_install; pause_menu ;;
        4) do_env_check; pause_menu ;;
        0|q|Q|exit) info "已退出菜单，欢迎随时再来！"; exit 0 ;;
        *) warn "无效选项「$pick」，请输入 0 到 4 之间的数字。" ;;
      esac
    else
      local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
      local port="${SAVED_PORT:-$DEFAULT_PORT}"
      local dom="${SAVED_DOMAIN:-}"
      local state_txt="${C_RED}● 已停止${C_RESET}"
      if systemctl is-active --quiet "$svc" 2>/dev/null; then
        state_txt="${C_GREEN}● 运行中${C_RESET}"
      fi
      local eng_ver="未知"
      if [ -f "$INSTALL_DIR/app/engine/workbuddy_daily.py" ]; then
        eng_ver="$(grep -m1 -oE 'v[0-9]+\.[0-9]+(\.[0-9]+)?' "$INSTALL_DIR/app/engine/workbuddy_daily.py" 2>/dev/null || echo '未知')"
      fi
      printf '  服务状态：%b ｜ 端口：%s ｜ 引擎：%s\n' "$state_txt" "$port" "$eng_ver" >&2
      if [ -n "$dom" ]; then
        printf '  访问地址：%shttps://%s%s\n' "$C_CYAN" "$dom" "$C_RESET" >&2
      else
        printf '  监听地址：%s:%s ｜ 目录：%s\n' "${SAVED_BIND:-0.0.0.0}" "$port" "$INSTALL_DIR" >&2
      fi
      printf '  ────────────────────────────────────────────────────────\n' >&2
      printf '    %s1)%s 查看运行状态与访问信息\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s2)%s 查看实时后台日志\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s3)%s 启动 / 重启面板服务\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s4)%s 停止面板服务\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s5)%s 修改端口 / 绑定或解绑域名\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s6)%s 重置网页管理员密码\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s7)%s 一键升级到最新版 %s（保留账号数据，失败自动回滚）%s\n' "$C_GREEN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s8)%s 备份账号数据与配置\n' "$C_CYAN" "$C_RESET" >&2
      printf '    %s9)%s 卸载本面板 %s（默认保留账号数据）%s\n' "$C_RED" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s0)%s 退出菜单\n' "$C_DIM" "$C_RESET" >&2
      printf '  ────────────────────────────────────────────────────────\n' >&2

      local pick=""
      printf '  请输入数字序号 [0-9]: ' >&2
      if ! read_line_tty pick; then
        printf '\n' >&2
        info "输入已结束，已退出管理菜单。"
        exit 0
      fi
      pick="$(printf '%s' "$pick" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
      case "$pick" in
        1) do_status; pause_menu ;;
        2) do_live_logs ;;
        3) do_restart_service; pause_menu ;;
        4) do_stop_service; pause_menu ;;
        5) wizard_custom_install; pause_menu ;;
        6) RESET_PWD_VAL=""; do_reset_password; pause_menu ;;
        7) do_upgrade; pause_menu ;;
        8) do_backup_data; pause_menu ;;
        9) do_uninstall; pause_menu ;;
        0|q|Q|exit) info "已退出管理菜单（随时输入 wbcheckin 可重新打开）。"; exit 0 ;;
        *) warn "无效选项「$pick」，请输入 0 到 9 之间的数字。" ;;
      esac
    fi
  done
}

# ---------------- 命令行参数解析与入口 ----------------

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
      -y|--yes) ASSUME_YES=1; CLI_INSTALL_DIRECT=1; shift ;;
      --dry-run) DRY_RUN=1; CLI_INSTALL_DIRECT=1; shift ;;
      --menu) FORCE_MENU=1; shift ;;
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
        PANEL_PORT="$2"; PANEL_PORT_GIVEN=1; validate_port "$PANEL_PORT"; CLI_INSTALL_DIRECT=1; shift 2 ;;
      --bind)
        [ "$#" -ge 2 ] || die "--bind 缺少地址参数"
        BIND_ADDR="$2"; BIND_ADDR_GIVEN=1; validate_bind_addr "$BIND_ADDR"; CLI_INSTALL_DIRECT=1; shift 2 ;;
      --domain)
        [ "$#" -ge 2 ] || die "--domain 缺少域名参数"
        DOMAIN="$(clean_domain "$2")"; DOMAIN_GIVEN=1; validate_domain "$DOMAIN"; CLI_INSTALL_DIRECT=1; shift 2 ;;
      --no-domain) NO_DOMAIN=1; DOMAIN=""; DOMAIN_GIVEN=1; CLI_INSTALL_DIRECT=1; shift ;;
      --caddy-mode)
        [ "$#" -ge 2 ] || die "--caddy-mode 缺少模式参数"
        CADDY_MODE="$2"; CADDY_MODE_GIVEN=1; validate_caddy_mode "$CADDY_MODE"; CLI_INSTALL_DIRECT=1; shift 2 ;;
      --password)
        [ "$#" -ge 2 ] || die "--password 缺少密码参数"
        INIT_PASSWORD="$2"
        [ "${#INIT_PASSWORD}" -ge 8 ] || die "--password 密码长度不能少于 8 位"
        CLI_INSTALL_DIRECT=1; shift 2 ;;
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

main() {
  parse_args "$@"
  init_tty_if_piped

  if [ "$INSTALL_DIR_GIVEN" = "0" ]; then
    INSTALL_DIR="${INSTALL_DIR_SELF:-$DEFAULT_INSTALL_DIR}"
  fi

  # 只读查询、重置密码与卸载绝不触发自动安装依赖
  case "${DO_STATUS}${DO_UNINSTALL}${DO_RESET_PWD}" in *1*) AUTO_DEPS=0 ;; esac

  if [ "$DO_STATUS" = "1" ]; then do_status; exit 0; fi
  if [ "$DO_RESET_PWD" = "1" ]; then do_reset_password; exit 0; fi
  if [ "$DO_UNINSTALL" = "1" ]; then do_uninstall; exit 0; fi
  if [ "$DO_UPGRADE" = "1" ]; then do_upgrade; exit 0; fi

  # 交互终端且未传非交互安装参数时，默认直接进入新手中文交互大菜单
  if { [ "$FORCE_MENU" = "1" ] || [ "$CLI_INSTALL_DIRECT" = "0" ]; } && [ "$ASSUME_YES" != "1" ] && has_tty; then
    run_interactive_menu
    exit 0
  fi

  # 非交互或命令行直装路径（兼容自动化脚本与批量部署）
  if [ "$ASSUME_YES" != "1" ] && ! has_tty; then
    warn "当前不是交互终端，将自动采用默认参数完成安装。"
  fi
  prefill_from_saved
  SERVICE_NAME="${SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  CADDY_MODE="${CADDY_MODE:-auto}"
  execute_install_pipeline
}

main "$@"
