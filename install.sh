#!/usr/bin/env bash
# WorkBuddy 自动签到管理面板 · 新手友好交互式一键搭建与运维脚本
# 适用平台：Linux（Debian / Ubuntu / Rocky / Alma / CentOS / Fedora）
# 运行形态：零容器直装（独立运行环境 + 系统后台服务），装完输入 wbcheckin 随时呼出管理菜单

set -euo pipefail

SCRIPT_VERSION="1.3.0"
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
else
  C_RESET=""; C_BOLD=""; C_DIM=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_CYAN=""
fi

# 提示输出统一走标准错误，避免污染交互选择函数的标准输出返回值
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

# 交互终端探测（兼容管道启动场景安全接回控制终端 /dev/tty）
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
DO_DIAGNOSE=0
DO_UPGRADE=0
DO_UNINSTALL=0
DO_RESET_PWD=0
RESET_PWD_VAL=""
DO_BACKUP=0
BACKUP_OUT_VAL=""
DO_RESTORE=0
RESTORE_FILE_VAL=""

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
APP_REPO_GIVEN=0
APP_REF="$APP_REF_DEFAULT"
APP_REF_GIVEN=0
SOURCE_DIR=""

# 运行期状态与中断回滚保护变量
CADDY_FILE=""
CADDY_BACKUP=""
CADDY_BACKED_UP=0
FW_PORT=""
FW_TOOL=""
TEMP_STAGE_DIR=""
STAGED_INSTALLER=""

# 从状态文件加载出的历史字段（默认值）
SAVED_SCRIPT_VERSION=""
SAVED_SERVICE_NAME=""
SAVED_PORT=""
SAVED_BIND=""
SAVED_DOMAIN=""
SAVED_CADDY_MODE=""
SAVED_CADDY_FILE=""
SAVED_APP_REPO=""
SAVED_APP_REF=""
SAVED_FW_PORT=""
SAVED_FW_TOOL=""

cleanup_temp_stage() {
  if [ -n "$TEMP_STAGE_DIR" ] && [ -d "$TEMP_STAGE_DIR" ]; then
    case "$TEMP_STAGE_DIR" in
      /tmp/*|/var/tmp/*) rm -rf "$TEMP_STAGE_DIR" 2>/dev/null || true ;;
    esac
  fi
  TEMP_STAGE_DIR=""
}

on_signal() {
  printf '\n' >&2
  warn "收到中断信号，正在检查是否需要还原配置..."
  if [ "$CADDY_BACKED_UP" = "1" ] && [ -n "$CADDY_BACKUP" ] && [ -f "$CADDY_BACKUP" ] && [ -n "$CADDY_FILE" ]; then
    cat "$CADDY_BACKUP" > "$CADDY_FILE" 2>/dev/null || true
    if command -v caddy >/dev/null 2>&1; then
      if caddy validate --config "$CADDY_FILE" >/dev/null 2>&1; then
        systemctl reload caddy >/dev/null 2>&1 || caddy reload --config "$CADDY_FILE" >/dev/null 2>&1 || true
      fi
    fi
    CADDY_BACKED_UP=0
    ok "已将共享反向代理配置还原到修改前状态"
  fi
  cleanup_temp_stage
  warn "若刚才已经运行到写入目录或启动服务步骤，可能存在部分文件；直接重新运行菜单脚本即可接续。"
  exit 130
}
trap on_signal INT TERM
trap cleanup_temp_stage EXIT

need_root_msg() {
  local extra="${1:-}" cmd=""
  if [ "$SELF_NAME" = "wbcheckin" ] && [ -x "$SHORTCUT_BIN" ]; then
    cmd="wbcheckin"
  elif [ -n "$SELF_PATH" ] && [ -f "$SELF_PATH" ]; then
    cmd="bash ${SELF_PATH}"
  else
    cmd="bash ${SELF_NAME}"
  fi
  if [ -n "$extra" ]; then
    cmd="${cmd} ${extra}"
  fi
  if command -v sudo >/dev/null 2>&1; then
    printf 'sudo %s' "$cmd"
  else
    printf 'su -c "%s"' "$cmd"
  fi
}

require_root() {
  if [ "$DRY_RUN" = "1" ]; then
    return 0
  fi
  if [ "$(id -u)" -ne 0 ]; then
    die "此操作需要管理员权限，请改用：$(need_root_msg "$*")"
  fi
}

# 拼错参数编辑距离提示
_levdist() {
  local a="$1" b="$2"
  local la=${#a} lb=${#b} i j cost
  local -a prev curr
  for ((j=0; j<=lb; j++)); do prev[j]=$j; done
  for ((i=1; i<=la; i++)); do
    curr[0]=$i
    for ((j=1; j<=lb; j++)); do
      if [ "${a:i-1:1}" = "${b:j-1:1}" ]; then cost=0; else cost=1; fi
      local d1=$(( prev[j] + 1 ))
      local d2=$(( curr[j-1] + 1 ))
      local d3=$(( prev[j-1] + cost ))
      local m=$d1
      [ "$d2" -lt "$m" ] && m=$d2
      [ "$d3" -lt "$m" ] && m=$d3
      curr[j]=$m
    done
    for ((j=0; j<=lb; j++)); do prev[j]=${curr[j]}; done
  done
  printf '%s' "${prev[lb]}"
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
  for cand in help yes dry-run menu status diagnose upgrade uninstall reset-password backup restore dir service-name port bind domain no-domain caddy-mode password repo ref source-dir skip-dns-check no-deps purge; do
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
  --diagnose               生成脱敏排障体检报告（不含任何密码/令牌，方便复制求助）
  --upgrade                原地升级程序并做健康门禁校验（失败自动回滚）
  --backup [输出路径]      热备份账号令牌库、设置与数据库（默认存至 /root）
  --restore [备份包路径]   从备份包一键恢复账号与运行数据（失败自动回滚）
  --uninstall              停止并移除后台服务、反代与本脚本放行的防火墙规则（默认保留数据）
  --purge                  配合 --uninstall 使用，连同账号与历史日志一并清空
  --reset-password [密码]  重置网页管理员密码（留空则自动生成随机强密码）
  --help                   显示本帮助说明

非交互全自动参数（批量部署 / 自动化测试用）：
  -y, --yes                跳过所有提问，采用默认值或命令行参数直接安装 / 运维
  --dry-run                仅预演全部步骤，不修改系统与文件
  --dir <路径>             安装目录（默认：${DEFAULT_INSTALL_DIR}）
  --service-name <名称>    系统服务名（默认：${DEFAULT_SERVICE_NAME}）
  --port <端口|auto>       监听端口，auto 自动避让已占用端口（默认：${DEFAULT_PORT}）
  --bind <地址>            监听网卡地址（默认：绑域名用 127.0.0.1，否则 0.0.0.0）
  --domain <域名>          绑定域名并自动配置 HTTPS 反向代理（复用本机 Caddy）
  --no-domain              不绑定域名（重跑时自动摘除旧域名反代块）
  --caddy-mode <模式>      反向代理模式：auto（自动探测）/ host（本机 Caddy）/ none（不接管）
  --password <密码>        指定初始管理员密码（8–128 位）
  --source-dir <路径>      从本机已有源码目录直接安装（离线或测试专用）
  --repo <仓库>            源码仓库（默认：${APP_REPO_DEFAULT}）
  --ref <分支或标签>       源码分支或标签（默认：${APP_REF_DEFAULT}）
  --skip-dns-check         跳过域名解析归属校验（套 CDN 代理回源时使用）
  --no-deps                禁止自动安装系统依赖，仅提示缺失项
EOF
}

# 交互提问函数（支持中文输入，区分输入结束 EOF，提示全走标准错误）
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

normalize_abs_dir() {
  local d="$1"
  while [ "${#d}" -gt 1 ] && [ "${d%/}" != "$d" ]; do
    d="${d%/}"
  done
  printf '%s' "$d"
}

validate_abs_dir() {
  local raw="$1" d
  case "$raw" in
    /*) ;;
    *) die "安装目录必须是绝对路径（以 / 开头），当前值：$raw" ;;
  esac
  if [[ "$raw" =~ [[:space:]\'\"\`\$\\\;\|\&\<\>] ]]; then
    die "安装目录不能包含空格、引号或特殊符号，当前值：$raw"
  fi
  case "/$raw/" in
    */../*|*/./*)
      die "安装目录不能包含相对跳转路径（.. 或 .），当前值：$raw"
      ;;
  esac
  d="$(normalize_abs_dir "$raw")"
  case "$d" in
    /|/opt|/etc|/usr|/usr/local|/var|/root|/home|/bin|/sbin|/lib|/lib64|/boot|/dev|/proc|/sys|/tmp|/run|/srv)
      die "为保护系统安全，不能直接使用系统关键目录：$d"
      ;;
  esac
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
      if [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
        local o1="${BASH_REMATCH[1]}" o2="${BASH_REMATCH[2]}" o3="${BASH_REMATCH[3]}" o4="${BASH_REMATCH[4]}"
        if [ "$((10#$o1))" -le 255 ] && [ "$((10#$o2))" -le 255 ] && [ "$((10#$o3))" -le 255 ] && [ "$((10#$o4))" -le 255 ]; then
          return 0
        fi
      fi
      die "监听地址无效「$1」：请填 127.0.0.1、0.0.0.0 或合法的本机网卡地址。"
      ;;
  esac
}

validate_password_len() {
  local pwd="$1" label="${2:-管理员密码}"
  if [ "${#pwd}" -lt 8 ]; then
    die "${label}长度不能少于 8 位。"
  fi
  if [ "${#pwd}" -gt 128 ]; then
    die "${label}长度不能超过 128 位。"
  fi
}

pick_python_bin() {
  if [ -n "$INSTALL_DIR" ] && [ -x "$INSTALL_DIR/.venv/bin/python" ]; then
    if "$INSTALL_DIR/.venv/bin/python" -c 'import sys' >/dev/null 2>&1; then
      printf '%s' "$INSTALL_DIR/.venv/bin/python"
      return 0
    fi
  fi
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  return 1
}

verify_sqlite_integrity() {
  local db_path="$1" py_bin check_out=""
  [ -f "$db_path" ] || return 0
  py_bin="$(pick_python_bin || true)"
  if [ -z "$py_bin" ]; then
    err "缺少可用 Python 环境，无法校验数据库完整性。"
    return 1
  fi
  if ! check_out="$("$py_bin" - "$db_path" 2>&1 <<'PYEOF'
import sqlite3
import sys

db_path = sys.argv[1]
conn = sqlite3.connect(db_path, timeout=10)
try:
    rows = conn.execute("PRAGMA integrity_check").fetchall()
finally:
    conn.close()
if not rows or len(rows) != 1 or str(rows[0][0]).strip().lower() != "ok":
    detail = "; ".join(str(r[0]) for r in rows[:5]) if rows else "空结果"
    print(f"数据库完整性异常：{detail}")
    sys.exit(1)
print("ok")
PYEOF
  )"; then
    err "数据库完整性校验未通过（${db_path}）：${check_out:-未知异常}"
    return 1
  fi
  return 0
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
      SAVED_SERVICE_NAME|SAVED_PORT|SAVED_BIND|SAVED_DOMAIN|SAVED_CADDY_MODE|SAVED_CADDY_FILE|SAVED_APP_REPO|SAVED_APP_REF|SAVED_SCRIPT_VERSION|SAVED_FW_PORT|SAVED_FW_TOOL)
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
    die "没有权限读取目录 $INSTALL_DIR，请改用管理员权限：$(need_root_msg "--dir $INSTALL_DIR --status")"
  fi
  if [ ! -f "$conf" ]; then
    die "目录 $INSTALL_DIR 存在但缺少 install.conf，多半是上次安装中途中断；请直接重跑安装脚本接续。"
  fi
  if [ ! -r "$conf" ]; then
    die "没有权限读取状态文件 $conf，请改用管理员权限执行：$(need_root_msg "--dir $INSTALL_DIR --status")"
  fi
  load_state_file "$conf" || die "无法解析状态文件 $conf。"
}

save_state_file() {
  local conf="$INSTALL_DIR/install.conf"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将写入状态文件 $conf，保存脚本副本并注册快捷命令 wbcheckin"
    return 0
  fi
  # 在子 shell 收紧权限掩码，避免污染主进程 umask
  (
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
SAVED_FW_PORT=${FW_PORT}
SAVED_FW_TOOL=${FW_TOOL}
EOF
  )
  chmod 600 "$conf"

  # 优先刷新随新版源码同步下来的 install.sh，其次回退复制当前运行脚本
  # 必须用临时文件 + mv 原子替换，避免原地截断正在运行的 bash 脚本 inode
  if [ -n "$STAGED_INSTALLER" ] && [ -f "$STAGED_INSTALLER" ]; then
    cp "$STAGED_INSTALLER" "$INSTALL_DIR/.install.sh.tmp.$$"
    chmod 755 "$INSTALL_DIR/.install.sh.tmp.$$"
    mv -f "$INSTALL_DIR/.install.sh.tmp.$$" "$INSTALL_DIR/install.sh"
    rm -f "$STAGED_INSTALLER" 2>/dev/null || true
    STAGED_INSTALLER=""
  elif [ -n "$SELF_PATH" ] && [ -f "$SELF_PATH" ] && [ "$SELF_PATH" != "$INSTALL_DIR/install.sh" ]; then
    cp "$SELF_PATH" "$INSTALL_DIR/.install.sh.tmp.$$"
    chmod 755 "$INSTALL_DIR/.install.sh.tmp.$$"
    mv -f "$INSTALL_DIR/.install.sh.tmp.$$" "$INSTALL_DIR/install.sh"
  fi

  # 默认服务实例安装时注册全局快捷命令 wbcheckin，测试隔离实例不覆盖默认命令
  if [ "$SERVICE_NAME" = "$DEFAULT_SERVICE_NAME" ] && [ -f "$INSTALL_DIR/install.sh" ] && [ -d "/usr/local/bin" ]; then
    ln -sf "$INSTALL_DIR/install.sh" "$SHORTCUT_BIN"
  fi
}

# 端口探测、冲突避让与本机防火墙放行/收回
collect_used_ports() {
  {
    if command -v ss >/dev/null 2>&1; then
      ss -ltnH 2>/dev/null | awk '{print $4}' | sed 's/.*://' || true
    elif command -v netstat >/dev/null 2>&1; then
      netstat -ltn 2>/dev/null | awk 'NR>2 {print $4}' | sed 's/.*://' || true
    fi
    if command -v docker >/dev/null 2>&1; then
      docker ps --format '{{.Ports}}' 2>/dev/null | tr ',' '\n' | sed -n 's/.*:\([0-9][0-9]*\)->.*/\1/p' || true
    fi
  } | grep -E '^[0-9]+$' | sort -nu || true
}

# 纯 POSIX awk 提取 NAT PREROUTING 端口转发区间（完全兼容 Debian/Ubuntu 默认 mawk 与 gawk）
collect_reserved_ranges() {
  if ! command -v iptables >/dev/null 2>&1; then return 0; fi
  iptables -t nat -S PREROUTING 2>/dev/null | awk '
    {
      line = $0
      while (match(line, /--dport[[:space:]]+[0-9]+(:[0-9]+)?/)) {
        tok = substr(line, RSTART, RLENGTH)
        sub(/^--dport[[:space:]]+/, "", tok)
        if (index(tok, ":") > 0) {
          sub(/:/, "-", tok)
          print tok
        } else {
          print tok "-" tok
        }
        line = substr(line, RSTART + RLENGTH)
      }
    }
  ' || true
}

port_in_ranges() {
  local p="$1" ranges="$2" r s e
  while IFS= read -r r; do
    [ -z "$r" ] && continue
    s="${r%%-*}"; e="${r#*-}"
    if [[ "$s" =~ ^[0-9]+$ ]] && [[ "$e" =~ ^[0-9]+$ ]]; then
      if [ "$p" -ge "$s" ] && [ "$p" -le "$e" ]; then return 0; fi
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
      if ss -ltnpH 2>/dev/null | grep -E ":${p}[[:space:]]" | grep -Eq "pid=${pid}([^0-9]|$)"; then
        return 0
      fi
    fi
  fi
  return 1
}

pick_free_port() {
  local start_p="${1:-$DEFAULT_PORT}" used ranges p
  used="$(collect_used_ports)"
  ranges="$(collect_reserved_ranges)"
  for ((p=start_p; p<=65000; p++)); do
    if [ -n "$used" ] && printf '%s\n' "$used" | grep -qx "$p"; then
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
  if [ -n "$used" ] && printf '%s\n' "$used" | grep -qx "$p"; then
    if ! port_is_owned_by_self "$p"; then
      die "端口 $p 已被其他程序占用，建议改用 auto 自动分配空闲端口。"
    fi
  fi
  if [ -n "$ranges" ] && port_in_ranges "$p" "$ranges"; then
    die "端口 $p 落在系统防火墙转发占用区间内，请换用其他端口。"
  fi
}

close_local_firewall_port() {
  local p="$1" tool="${2:-}"
  [ -n "$p" ] || return 0
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将收回本脚本此前在系统防火墙放行的 TCP ${p} 端口规则"
    return 0
  fi
  if { [ "$tool" = "ufw" ] || [ -z "$tool" ]; } && command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "Status: active"; then
    if ufw --force delete allow "${p}/tcp" >/dev/null 2>&1; then
      ok "已收回本机系统防火墙（ufw）的 TCP ${p} 端口放行规则"
    fi
  elif { [ "$tool" = "firewalld" ] || [ -z "$tool" ]; } && command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    if firewall-cmd --permanent --remove-port="${p}/tcp" >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1; then
      ok "已收回本机系统防火墙（firewalld）的 TCP ${p} 端口放行规则"
    fi
  fi
}

reconcile_local_firewall() {
  local new_port="$1" prev_port="${2:-}" prev_tool="${3:-}"
  # 仅本机监听时无需公网放行；若旧版放行过则自动收回
  if [ "$BIND_ADDR" = "127.0.0.1" ] || [ "$BIND_ADDR" = "::1" ]; then
    if [ -n "$prev_port" ]; then
      close_local_firewall_port "$prev_port" "$prev_tool"
    fi
    FW_PORT=""
    FW_TOOL=""
    return 0
  fi

  # 端口变更时先收回旧端口放行规则
  if [ -n "$prev_port" ] && [ "$prev_port" != "$new_port" ]; then
    close_local_firewall_port "$prev_port" "$prev_tool"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 若本机启用了 ufw 或 firewalld，将自动放行 TCP ${new_port} 端口"
    return 0
  fi

  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "Status: active"; then
    if ufw status 2>/dev/null | grep -Eq "^${new_port}/tcp([[:space:]]|\(v6\)).*ALLOW"; then
      if [ "$prev_port" = "$new_port" ] && [ "$prev_tool" = "ufw" ]; then
        FW_PORT="$prev_port"; FW_TOOL="ufw"
      else
        FW_PORT=""; FW_TOOL=""
        info "系统防火墙（ufw）已放行 TCP ${new_port} 端口（沿用既有规则）"
      fi
    elif ufw allow "${new_port}/tcp" comment "wbcheckin-${SERVICE_NAME}" >/dev/null 2>&1; then
      FW_PORT="$new_port"; FW_TOOL="ufw"
      ok "已自动在系统防火墙（ufw）放行 TCP ${new_port} 端口"
    fi
  elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    if firewall-cmd --query-port="${new_port}/tcp" >/dev/null 2>&1; then
      if [ "$prev_port" = "$new_port" ] && [ "$prev_tool" = "firewalld" ]; then
        FW_PORT="$prev_port"; FW_TOOL="firewalld"
      else
        FW_PORT=""; FW_TOOL=""
        info "系统防火墙（firewalld）已放行 TCP ${new_port} 端口（沿用既有规则）"
      fi
    elif firewall-cmd --permanent --add-port="${new_port}/tcp" >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1; then
      FW_PORT="$new_port"; FW_TOOL="firewalld"
      ok "已自动在系统防火墙（firewalld）放行 TCP ${new_port} 端口"
    fi
  else
    FW_PORT=""; FW_TOOL=""
  fi
}

# 系统信息与依赖自动补齐
get_os_pretty() {
  local pretty=""
  if [ -r /etc/os-release ]; then
    pretty="$(awk -F= '/^PRETTY_NAME=/{gsub(/"/,"",$2); print $2; exit}' /etc/os-release 2>/dev/null || true)"
  fi
  if [ -n "$pretty" ]; then
    printf '%s' "$pretty"
  else
    uname -sr 2>/dev/null || printf 'Linux'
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
    die "当前系统不支持系统后台服务管理（systemd），无法完成托管安装。"
  fi
  if [ "$need_curl" = "0" ] && [ "$need_py" = "0" ] && [ "$need_git" = "0" ]; then
    ok "系统基础环境齐全（$(python3 --version 2>&1)）"
    return 0
  fi
  if [ "$AUTO_DEPS" = "0" ]; then
    die "缺少必要运行组件（Python 3.10+ / 独立虚拟环境模块 venv / curl），因指定了 --no-deps 已停止。"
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
      apt-get update -qq || true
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
      die "无法识别当前系统软件源管理工具，请先手动安装 python3（3.10 及以上）、python3-venv 与 curl。"
      ;;
  esac

  command -v curl >/dev/null 2>&1 || die "自动安装 curl 失败，请检查软件源后重试。"
  python_ready || die "Python 3.10+ 或独立虚拟环境模块仍不可用（当前：$(python3 --version 2>&1 || echo 未安装)）。"
  ok "缺失组件已自动补齐并通过核验（$(python3 --version 2>&1)）"
}

# 共享本机 Caddy 反向代理安全接入（带冲突拦截、备份、校验、回滚与中断保护）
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
  [ -z "$pub_ip" ] && { warn "未能探测本机公网地址，跳过域名解析归属校验。"; return 0; }
  resolved="$(getent ahostsv4 "$dom" 2>/dev/null | awk '{print $1}' | sort -u || true)"
  if [ -z "$resolved" ]; then
    die "域名 $dom 还未查到解析记录。请先在域名商添加一条 A 记录指向 ${pub_ip}，或追加 --skip-dns-check 跳过检查。"
  fi
  if ! printf '%s\n' "$resolved" | grep -qx "$pub_ip"; then
    die "域名 $dom 当前指向（$(printf '%s' "$resolved" | tr '\n' ' ')），不是本机公网地址 ${pub_ip}。若开了 CDN 代理回源，请用 --skip-dns-check 跳过校验。"
  fi
  ok "域名解析核验通过：${dom} → ${pub_ip}"
}

ensure_trailing_newline() {
  local f="$1"
  [ -s "$f" ] || return 0
  local last_hex
  last_hex="$(tail -c 1 "$f" 2>/dev/null | od -An -tx1 2>/dev/null | tr -d '[:space:]' || true)"
  if [ "$last_hex" != "0a" ]; then
    printf '\n' >> "$f"
  fi
}

strip_caddy_managed_block() {
  local cfg="$1" marker="$2" tmp
  grep -q "# >>> ${marker} managed block" "$cfg" 2>/dev/null || return 0
  tmp="$(mktemp)"
  awk -v s="# >>> ${marker} managed block" -v e="# <<< ${marker} managed block <<<" '
    index($0, s) == 1 { skip = 1; next }
    index($0, e) == 1 { skip = 0; next }
    !skip { lines[++n] = $0 }
    END {
      while (n > 0 && lines[n] ~ /^[[:space:]]*$/) { n-- }
      for (i = 1; i <= n; i++) print lines[i]
    }
  ' "$cfg" > "$tmp"
  cat "$tmp" > "$cfg"
  rm -f "$tmp"
}

append_caddy_managed_block() {
  local cfg="$1" dom="$2" port="$3" marker="$4"
  strip_caddy_managed_block "$cfg" "$marker"
  ensure_trailing_newline "$cfg"
  if [ -s "$cfg" ]; then
    printf '\n' >> "$cfg"
  fi
  cat >> "$cfg" <<EOF
# >>> ${marker} managed block —— 由 install.sh 维护，请勿手改 ($(date '+%Y-%m-%d %H:%M:%S')) >>>
${dom} {
    encode gzip
    reverse_proxy 127.0.0.1:${port}
}
# <<< ${marker} managed block <<<
EOF
}

check_caddy_domain_conflict() {
  local cfg="$1" dom="$2" marker="$3" stripped_tmp dom_re
  stripped_tmp="$(mktemp)"
  cp "$cfg" "$stripped_tmp"
  strip_caddy_managed_block "$stripped_tmp" "$marker"
  dom_re="${dom//./\\.}"
  if grep -Ev '^[[:space:]]*#' "$stripped_tmp" | grep -Eq "(^|[[:space:],])(https?://)?${dom_re}(:[0-9]+)?([[:space:],{]|$)"; then
    rm -f "$stripped_tmp"
    return 0
  fi
  rm -f "$stripped_tmp"
  return 1
}

prune_own_caddy_backups() {
  local cfg="$1" dir base f
  dir="$(dirname "$cfg")"
  base="$(basename "$cfg")"
  local -a backups=()
  while IFS= read -r f; do
    if [ -n "$f" ]; then
      backups+=("$f")
    fi
  done < <(find "$dir" -maxdepth 1 -type f -name "${base}.bak-*-preWbCheckinPanel" -printf '%T@ %p\n' 2>/dev/null | sort -rn | awk '{sub(/^[^ ]+ /, ""); print}' || true)
  local idx
  for ((idx=3; idx<${#backups[@]}; idx++)); do
    rm -f "${backups[idx]}" 2>/dev/null || true
  done
}

reload_host_caddy() {
  local cfg="$1"
  if systemctl is-active --quiet caddy 2>/dev/null; then
    systemctl reload caddy >/dev/null 2>&1 && return 0
    return 1
  fi
  if caddy reload --config "$cfg" >/dev/null 2>&1; then
    return 0
  fi
  return 2
}

apply_host_caddy_domain() {
  local cfg="$1" dom="$2" port="$3" marker="$SERVICE_NAME"
  if check_caddy_domain_conflict "$cfg" "$dom" "$marker"; then
    die "域名 ${dom} 在 ${cfg} 中已被其他站点占用，为保护现有网站已中止修改。"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将备份 ${cfg}，写入 ${dom} → 127.0.0.1:${port} 站点块并校验重载本机 Caddy"
    CADDY_FILE="$cfg"
    return 0
  fi

  CADDY_FILE="$cfg"
  CADDY_BACKUP="${cfg}.bak-$(date +%Y%m%d-%H%M%S)-$$-preWbCheckinPanel"
  cp -p "$cfg" "$CADDY_BACKUP"
  CADDY_BACKED_UP=1

  append_caddy_managed_block "$cfg" "$dom" "$port" "$marker"

  if ! caddy validate --config "$cfg" >/dev/null 2>&1; then
    cat "$CADDY_BACKUP" > "$cfg"
    CADDY_BACKED_UP=0
    die "本机 Caddy 配置校验失败，已自动回滚到修改前状态，原站点不受任何影响。"
  fi

  local reload_rc=0
  reload_host_caddy "$cfg" || reload_rc=$?
  if [ "$reload_rc" -ne 0 ]; then
    cat "$CADDY_BACKUP" > "$cfg"
    reload_host_caddy "$cfg" >/dev/null 2>&1 || true
    CADDY_BACKED_UP=0
    if [ "$reload_rc" -eq 2 ]; then
      die "本机 Caddy 服务当前未启动，已自动回滚配置。请先运行 systemctl enable --now caddy 后再绑定域名。"
    fi
    die "本机 Caddy 重载失败，已自动回滚到修改前备份。"
  fi

  CADDY_BACKED_UP=0
  prune_own_caddy_backups "$cfg"
  ok "已安全接入本机 Caddy，自动签发免费加密证书：https://${dom}"
}

remove_host_caddy_domain() {
  local cfg="$1" marker="$2"
  [ -n "$cfg" ] && [ -f "$cfg" ] || return 0
  grep -q "# >>> ${marker} managed block" "$cfg" 2>/dev/null || return 0
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将从 ${cfg} 摘除 ${marker} 域名配置块并重载本机 Caddy"
    return 0
  fi
  CADDY_FILE="$cfg"
  CADDY_BACKUP="${cfg}.bak-$(date +%Y%m%d-%H%M%S)-$$-preWbCheckinPanel"
  cp -p "$cfg" "$CADDY_BACKUP"
  CADDY_BACKED_UP=1
  strip_caddy_managed_block "$cfg" "$marker"
  if caddy validate --config "$cfg" >/dev/null 2>&1; then
    local reload_rc=0
    reload_host_caddy "$cfg" || reload_rc=$?
    if [ "$reload_rc" -eq 0 ]; then
      CADDY_BACKED_UP=0
      prune_own_caddy_backups "$cfg"
      ok "已从本机 Caddy 干净摘除域名反代配置并重载"
      return 0
    elif [ "$reload_rc" -eq 2 ]; then
      CADDY_BACKED_UP=0
      prune_own_caddy_backups "$cfg"
      ok "已从本机 Caddy 配置摘除域名反代块（当前 Caddy 服务未运行，无需重载）"
      return 0
    fi
  fi
  cat "$CADDY_BACKUP" > "$cfg"
  reload_host_caddy "$cfg" >/dev/null 2>&1 || true
  CADDY_BACKED_UP=0
  warn "摘除域名块后校验或重载失败，已自动还原备份，请检查 ${cfg}"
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

# 安全解压源码压缩包（拒绝路径穿越与符号链接成员）
safe_extract_zip() {
  local zip_file="$1" out_dir="$2"
  python3 - "$zip_file" "$out_dir" <<'PYEOF'
import os
import stat
import sys
import zipfile

zip_path, dest_dir = sys.argv[1], os.path.abspath(sys.argv[2])
os.makedirs(dest_dir, exist_ok=True)
with zipfile.ZipFile(zip_path, "r") as zf:
    infos = zf.infolist()
    if not infos:
        raise SystemExit("源码压缩包为空")
    for info in infos:
        name = info.filename
        if not name or name.startswith("/") or "\\" in name or ".." in [p for p in name.split("/") if p]:
            raise SystemExit(f"压缩包包含非法路径或目录穿越风险：{name}")
        # 拒绝压缩包内携带软链接，避免解压穿透目录
        unix_mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(unix_mode):
            raise SystemExit(f"压缩包包含不安全的符号链接：{name}")
        target = os.path.abspath(os.path.join(dest_dir, name))
        if target != dest_dir and not target.startswith(dest_dir + os.sep):
            raise SystemExit(f"压缩包存在目录穿越风险：{name}")
    zf.extractall(dest_dir)
PYEOF
}

# 多源拉取与全量语法门禁（完整保留 data/ 目录不动）
sync_app_code() {
  local target_app="$INSTALL_DIR/app"
  STAGED_INSTALLER=""
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将同步程序源码到 ${target_app}（完整保留 ${INSTALL_DIR}/data）"
    return 0
  fi
  mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/data"
  chmod 700 "$INSTALL_DIR/data"

  local stage
  stage="$(mktemp -d)"
  TEMP_STAGE_DIR="$stage"

  if [ -n "$SOURCE_DIR" ]; then
    if [ ! -d "$SOURCE_DIR/panel" ] || [ ! -f "$SOURCE_DIR/engine/workbuddy_daily.py" ] || [ ! -f "$SOURCE_DIR/requirements.txt" ]; then
      cleanup_temp_stage
      die "本地源码目录不完整：${SOURCE_DIR}"
    fi
    cp -a "$SOURCE_DIR/panel" "$stage/panel"
    cp -a "$SOURCE_DIR/engine" "$stage/engine"
    cp -a "$SOURCE_DIR/requirements.txt" "$stage/requirements.txt"
    if [ -f "$SOURCE_DIR/LICENSE" ]; then cp -a "$SOURCE_DIR/LICENSE" "$stage/LICENSE"; fi
    if [ -f "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" ]; then cp -a "$SOURCE_DIR/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"; fi
    if [ -f "$SOURCE_DIR/install.sh" ]; then cp -a "$SOURCE_DIR/install.sh" "$stage/install.sh"; fi
  else
    info "正在拉取程序源码（仓库 ${APP_REPO}，版本 ${APP_REF}）..."
    local cloned=0
    if command -v git >/dev/null 2>&1; then
      if command -v timeout >/dev/null 2>&1; then
        if GIT_TERMINAL_PROMPT=0 timeout 45 git clone --depth 1 -b "$APP_REF" "https://github.com/${APP_REPO}.git" "$stage/repo" >/dev/null 2>&1; then
          cloned=1
        fi
      else
        if GIT_TERMINAL_PROMPT=0 git clone --depth 1 -b "$APP_REF" "https://github.com/${APP_REPO}.git" "$stage/repo" >/dev/null 2>&1; then
          cloned=1
        fi
      fi
    fi

    if [ "$cloned" = "0" ]; then
      local -a zip_urls=(
        "https://codeload.github.com/${APP_REPO}/zip/refs/heads/${APP_REF}"
        "https://codeload.github.com/${APP_REPO}/zip/refs/tags/${APP_REF}"
        "https://api.github.com/repos/${APP_REPO}/zipball/${APP_REF}"
      )
      if [ -n "${WB_MIRROR_PREFIX:-}" ]; then
        local custom_prefix="${WB_MIRROR_PREFIX%/}"
        zip_urls+=("${custom_prefix}/https://github.com/${APP_REPO}/archive/refs/heads/${APP_REF}.zip")
      else
        zip_urls+=(
          "https://gh-proxy.org/https://github.com/${APP_REPO}/archive/refs/heads/${APP_REF}.zip"
          "https://ghfast.top/https://github.com/${APP_REPO}/archive/refs/heads/${APP_REF}.zip"
        )
      fi
      local got_zip=0 u
      for u in "${zip_urls[@]}"; do
        rm -rf "$stage/src.zip" "$stage/unzipped" 2>/dev/null || true
        if curl -fsSL --proto '=https' --tlsv1.2 --max-time 45 "$u" -o "$stage/src.zip" 2>/dev/null && [ -s "$stage/src.zip" ]; then
          if safe_extract_zip "$stage/src.zip" "$stage/unzipped" >/dev/null 2>&1; then
            local top_dir
            top_dir="$(find "$stage/unzipped" -maxdepth 1 -mindepth 1 -type d | head -n 1 || true)"
            if [ -n "$top_dir" ] && [ -f "$top_dir/panel/server.py" ] && [ -f "$top_dir/engine/workbuddy_daily.py" ]; then
              mv "$top_dir" "$stage/repo"
              got_zip=1
              break
            fi
          fi
        fi
      done
      if [ "$got_zip" = "0" ]; then
        cleanup_temp_stage
        die "拉取源码失败（已自动尝试直连与备选加速源）。请检查服务器出网连通性，或下载离线源码后通过 --source-dir 指定目录安装。"
      fi
    fi

    if [ ! -f "$stage/repo/panel/server.py" ] || [ ! -f "$stage/repo/engine/workbuddy_daily.py" ] || [ ! -f "$stage/repo/requirements.txt" ]; then
      cleanup_temp_stage
      die "拉取到的源码缺少核心文件，已中止安装。"
    fi
    mv "$stage/repo/panel" "$stage/panel"
    mv "$stage/repo/engine" "$stage/engine"
    mv "$stage/repo/requirements.txt" "$stage/requirements.txt"
    if [ -f "$stage/repo/LICENSE" ]; then mv "$stage/repo/LICENSE" "$stage/LICENSE"; fi
    if [ -f "$stage/repo/THIRD_PARTY_NOTICES.md" ]; then mv "$stage/repo/THIRD_PARTY_NOTICES.md" "$stage/THIRD_PARTY_NOTICES.md"; fi
    if [ -f "$stage/repo/install.sh" ]; then mv "$stage/repo/install.sh" "$stage/install.sh"; fi
  fi

  # 全量语法门禁：内存编译校验 panel/ 与 engine/ 下所有 Python 文件（不生成残留 .pyc 缓存）
  if ! python3 -B - "$stage/panel" "$stage/engine" >/dev/null 2>&1 <<'PYEOF'
import os
import sys

checked = 0
for root_dir in sys.argv[1:]:
    for cur, _, files in os.walk(root_dir):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(cur, fn)
            with open(path, "rb") as fp:
                src = fp.read()
            compile(src, path, "exec")
            checked += 1
if checked == 0:
    raise SystemExit("未检测到可校验的程序源码")
PYEOF
  then
    cleanup_temp_stage
    die "程序语法门禁检查未通过，已拒绝写入（旧版本不受影响）。"
  fi

  rm -rf "${target_app}.new"
  mkdir -p "${target_app}.new"
  cp -a "$stage/panel" "${target_app}.new/panel"
  cp -a "$stage/engine" "${target_app}.new/engine"
  cp -a "$stage/requirements.txt" "${target_app}.new/requirements.txt"
  if [ -f "$stage/LICENSE" ]; then cp -a "$stage/LICENSE" "${target_app}.new/LICENSE"; fi
  if [ -f "$stage/THIRD_PARTY_NOTICES.md" ]; then cp -a "$stage/THIRD_PARTY_NOTICES.md" "${target_app}.new/THIRD_PARTY_NOTICES.md"; fi

  # 若随源码附带合法的 install.sh，则暂存以便健康门禁通过后一并刷新管理脚本
  if [ -s "$stage/install.sh" ] && bash -n "$stage/install.sh" >/dev/null 2>&1 && grep -qF -e "WorkBuddy 自动签到管理面板" "$stage/install.sh"; then
    cp "$stage/install.sh" "${target_app}.new/.installer.sh"
    chmod 755 "${target_app}.new/.installer.sh"
    STAGED_INSTALLER="${target_app}/.installer.sh"
  fi

  cleanup_temp_stage

  rm -rf "${target_app}.prev"
  if [ -d "$target_app" ]; then
    mv "$target_app" "${target_app}.prev"
  fi
  mv "${target_app}.new" "$target_app"
  ok "程序代码已同步并完成全量语法核验"
}

venv_is_healthy() {
  local venv_dir="$1" sys_ver="" venv_ver=""
  [ -x "$venv_dir/bin/python" ] || return 1
  [ -x "$venv_dir/bin/pip" ] || return 1
  "$venv_dir/bin/python" -c 'import sys, ssl, sqlite3; assert sys.version_info >= (3, 10)' >/dev/null 2>&1 || return 1
  "$venv_dir/bin/pip" --version >/dev/null 2>&1 || return 1
  if command -v python3 >/dev/null 2>&1; then
    sys_ver="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
    venv_ver="$("$venv_dir/bin/python" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
    if [ -n "$sys_ver" ] && [ -n "$venv_ver" ] && [ "$sys_ver" != "$venv_ver" ]; then
      return 1
    fi
  fi
  return 0
}

setup_python_venv() {
  local venv_dir="$INSTALL_DIR/.venv"
  local req_file="$INSTALL_DIR/app/requirements.txt"
  local stamp_file="$venv_dir/.req.sha256"
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将检查或创建隔离运行环境 ${venv_dir} 并安装唯一依赖 requests"
    return 0
  fi
  if [ -d "$venv_dir" ] && ! venv_is_healthy "$venv_dir"; then
    warn "检测到旧独立运行环境已损坏或与当前系统 Python 版本不匹配，正在自动重建（不影响账号数据）..."
    rm -rf "$venv_dir"
  fi
  if [ ! -x "$venv_dir/bin/python" ]; then
    info "正在创建独立运行环境（仅安装 1 个轻量依赖，通常 5 秒内完成）..."
    python3 -m venv "$venv_dir" || { err "创建独立运行环境失败。"; return 1; }
  fi

  local req_hash="" old_hash=""
  req_hash="$(sha256sum "$req_file" 2>/dev/null | awk '{print $1}' || true)"
  if [ -f "$stamp_file" ]; then
    old_hash="$(cat "$stamp_file" 2>/dev/null || true)"
  fi

  # 依赖清单未变化且核心网络库已就绪时直接复用，既省时又免疫临时断网
  if [ -n "$req_hash" ] && [ "$req_hash" = "$old_hash" ] && "$venv_dir/bin/python" -c "import requests" >/dev/null 2>&1; then
    ok "独立运行环境与依赖无变化，已快速复用"
    return 0
  fi

  if ! "$venv_dir/bin/pip" install --disable-pip-version-check -q -r "$req_file"; then
    warn "官方软件源较慢，自动切换国内清华镜像源继续安装..."
    if ! "$venv_dir/bin/pip" install --disable-pip-version-check -q -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$req_file"; then
      warn "清华镜像源暂不可用，自动尝试阿里云镜像源..."
      if ! "$venv_dir/bin/pip" install --disable-pip-version-check -q -i https://mirrors.aliyun.com/pypi/simple/ -r "$req_file"; then
        err "安装基础网络库 requests 失败，请检查服务器网络连通性。"
        return 1
      fi
    fi
  fi

  if ! "$venv_dir/bin/python" -c "import requests" >/dev/null 2>&1; then
    err "运行环境依赖自检失败。"
    return 1
  fi
  if [ -n "$req_hash" ]; then
    printf '%s\n' "$req_hash" > "$stamp_file"
  fi
  ok "独立运行环境就绪"
  return 0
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
  require_root

  INSTALL_DIR="$(normalize_abs_dir "$INSTALL_DIR")"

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
  local prev_fw_port="${SAVED_FW_PORT:-}"
  local prev_fw_tool="${SAVED_FW_TOOL:-}"

  # 前置域名与本机 Caddy 冲突校验（尽早拦截，绝不做到一半才报错）
  local detected_caddy=""
  if [ -n "$DOMAIN" ] && [ "$CADDY_MODE" != "none" ]; then
    check_domain_dns_matches "$DOMAIN"
    detected_caddy="$(detect_host_caddy_file || true)"
    if [ "$CADDY_MODE" = "host" ] && [ -z "$detected_caddy" ]; then
      die "指定了 --caddy-mode host，但本机未找到 Caddy 配置文件。"
    fi
    if [ -n "$detected_caddy" ] && check_caddy_domain_conflict "$detected_caddy" "$DOMAIN" "$SERVICE_NAME"; then
      die "域名 ${DOMAIN} 在 ${detected_caddy} 中已被其他站点占用，为保护现有网站已中止修改。"
    fi
  fi

  check_system_resources
  ensure_dependencies
  sync_app_code
  setup_python_venv || die "独立运行环境准备失败，请检查上方错误提示。"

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
  reconcile_local_firewall "$PANEL_PORT" "$prev_fw_port" "$prev_fw_tool"

  # 面板健康通过后再切换/摘除共享 Caddy 配置，防止前半程失败把旧反代拆坏
  local pub_ip access_url
  pub_ip="$(get_public_ip)"
  if [ -n "$DOMAIN" ]; then
    if [ "$CADDY_MODE" != "none" ] && [ -n "$detected_caddy" ]; then
      if [ -n "$prev_caddy_file" ] && [ "$prev_caddy_file" != "$detected_caddy" ]; then
        remove_host_caddy_domain "$prev_caddy_file" "$SERVICE_NAME"
      fi
      apply_host_caddy_domain "$detected_caddy" "$DOMAIN" "$PANEL_PORT"
      access_url="https://${DOMAIN}"
    else
      if [ -n "$prev_caddy_file" ]; then
        remove_host_caddy_domain "$prev_caddy_file" "$SERVICE_NAME"
      fi
      CADDY_FILE=""
      access_url="http://127.0.0.1:${PANEL_PORT}（配好反向代理后访问 https://${DOMAIN}）"
      print_manual_nginx_snippet "$DOMAIN" "$PANEL_PORT"
    fi
  else
    if [ -n "$prev_caddy_file" ]; then
      remove_host_caddy_domain "$prev_caddy_file" "$SERVICE_NAME"
    fi
    CADDY_FILE=""
    if [ "$BIND_ADDR" = "127.0.0.1" ] || [ "$BIND_ADDR" = "::1" ]; then
      access_url="http://127.0.0.1:${PANEL_PORT}"
    elif [ -n "$pub_ip" ]; then
      access_url="http://${pub_ip}:${PANEL_PORT}"
    else
      access_url="http://<你的服务器公网IP>:${PANEL_PORT}"
    fi
  fi

  if [ "$DRY_RUN" != "1" ]; then
    rm -rf "$INSTALL_DIR/app.prev" 2>/dev/null || true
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
  local disk_avail
  disk_avail="$(df -Ph / 2>/dev/null | awk 'NR==2{print $4}' || true)"
  printf '\n  %s服务器环境自检结果%s\n' "$C_BOLD" "$C_RESET" >&2
  printf '  操作系统    ：%s\n' "$(get_os_pretty)" >&2
  printf '  内存 / 磁盘 ：%s / 根分区剩余 %s\n' "$(get_mem_summary)" "${disk_avail:-未知}" >&2
  local pub
  pub="$(get_public_ip)"
  printf '  公网 IP     ：%s\n' "${pub:-未能自动获取}" >&2
  if python_ready; then
    ok "Python 环境：$(python3 --version 2>&1)（支持独立虚拟环境）"
  else
    warn "Python 环境：未满足 3.10+ 或缺少独立虚拟环境模块（选择安装时会自动帮你补装）"
  fi
  if command -v systemctl >/dev/null 2>&1; then
    ok "后台服务托管：系统服务管理（systemd）可用"
  else
    err "后台服务托管：未检测到系统服务管理（systemd）"
  fi
  local c_cfg
  c_cfg="$(detect_host_caddy_file || true)"
  if [ -n "$c_cfg" ]; then
    ok "网页反向代理：检测到本机 Caddy（${c_cfg}），绑域名可自动签发免费加密证书"
  elif command -v nginx >/dev/null 2>&1; then
    info "网页反向代理：检测到 Nginx（绑域名时会为你生成可直接粘贴的配置片段）"
  else
    info "网页反向代理：未检测到 Caddy / Nginx（可直接用 公网IP:端口 或加密隧道访问）"
  fi
  local free_p
  free_p="$(pick_free_port "$DEFAULT_PORT")"
  ok "推荐空闲端口：${free_p}（已自动避开本机占用与防火墙转发区间）"
  if curl -fsS --max-time 6 -o /dev/null "https://api.github.com/repos/${APP_REPO}" 2>/dev/null; then
    ok "源码源连通性：GitHub 直连正常可达"
  else
    warn "源码源连通性：直连 GitHub 超时或较慢（安装时会自动切换备选加速源）"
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
  if [ -n "${SAVED_SCRIPT_VERSION:-}" ]; then
    printf '  脚本版本：v%s（安装记录：v%s）\n' "$SCRIPT_VERSION" "$SAVED_SCRIPT_VERSION"
  else
    printf '  脚本版本：v%s\n' "$SCRIPT_VERSION"
  fi
  printf '  监听地址：%s:%s\n' "$bind" "$port"
  if [ -n "$dom" ]; then
    printf '  绑定域名：https://%s\n' "$dom"
  else
    local pub
    pub="$(get_public_ip)"
    if [ "$bind" = "0.0.0.0" ] && [ -n "$pub" ]; then
      printf '  访问地址：http://%s:%s\n' "$pub" "$port"
    else
      printf '  访问地址：http://127.0.0.1:%s（可通过 SSH 加密隧道转发）\n' "$port"
    fi
  fi
  if [ -n "${SAVED_FW_PORT:-}" ]; then
    printf '  防火墙  ：本脚本已放行 TCP %s（%s）\n' "$SAVED_FW_PORT" "${SAVED_FW_TOOL:-自动}"
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    ok "后台服务状态：运行中"
  else
    err "后台服务状态：未运行（在菜单中选「启动 / 重启面板服务」即可拉起）"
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
  if ! command -v journalctl >/dev/null 2>&1; then
    err "当前系统未安装 journalctl，无法查看实时后台日志。"
    return 1
  fi
  info "正在打开 ${svc} 实时后台日志（按 Ctrl+C 即可退出日志返回菜单）..."
  # 用非空捕获 trap ':' INT（绝不用 trap '' INT），防止 SIG_IGN 继承到 journalctl 导致 Ctrl+C 无法退出
  trap ':' INT
  journalctl -u "$svc" -f -n 40 --no-pager || true
  trap on_signal INT TERM
}

do_restart_service() {
  require_root
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  info "正在启动 / 重启服务 ${svc}..."
  systemctl reset-failed "$svc" 2>/dev/null || true
  if ! systemctl restart "$svc"; then
    err "启动 / 重启服务 ${svc} 失败，请查看后台日志。"
    return 1
  fi
  verify_panel_health "$port" || { err "重启后健康探针未通过，请查看日志。"; return 1; }
}

do_stop_service() {
  require_root
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  info "正在停止服务 ${svc}..."
  if ! systemctl stop "$svc"; then
    err "停止服务 ${svc} 失败。"
    return 1
  fi
  ok "服务 ${svc} 已停止（定时签到将同步暂停，随时可在菜单重新启动）"
}

do_diagnose() {
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  local bind="${SAVED_BIND:-0.0.0.0}"
  local dom="${SAVED_DOMAIN:-}"
  local caddy_mode="${SAVED_CADDY_MODE:-auto}"
  local py_bin
  py_bin="$(pick_python_bin || true)"

  local now_ts disk_avail data_size_h venv_state svc_active svc_enabled
  now_ts="$(date '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null || echo '未知')"
  disk_avail="$(df -Ph / 2>/dev/null | awk 'NR==2{print $4}' || true)"
  data_size_h="$(du -sh "$INSTALL_DIR/data" 2>/dev/null | awk '{print $1}' || true)"

  if [ -d "$INSTALL_DIR/.venv" ] && venv_is_healthy "$INSTALL_DIR/.venv"; then
    venv_state="正常（$("$INSTALL_DIR/.venv/bin/python" --version 2>&1)）"
  elif [ -d "$INSTALL_DIR/.venv" ]; then
    venv_state="异常（建议运行 --upgrade 自动重建）"
  else
    venv_state="缺失（建议重跑安装脚本）"
  fi

  svc_active="$(systemctl is-active "$svc" 2>/dev/null || echo 'inactive')"
  svc_enabled="$(systemctl is-enabled "$svc" 2>/dev/null || echo 'unknown')"

  local eng_ver="未知" core_state="缺失（建议 --upgrade 修复）"
  if [ -f "$INSTALL_DIR/app/panel/server.py" ] && [ -f "$INSTALL_DIR/app/engine/workbuddy_daily.py" ]; then
    eng_ver="$(grep -m1 -oE 'v[0-9]+\.[0-9]+(\.[0-9]+)?' "$INSTALL_DIR/app/engine/workbuddy_daily.py" 2>/dev/null || echo '未知')"
    core_state="完整（签到引擎 ${eng_ver}）"
  fi

  local conf_perm data_perm db_state="尚未生成"
  conf_perm="$(stat -c '%a' "$INSTALL_DIR/install.conf" 2>/dev/null || echo '不可读')"
  data_perm="$(stat -c '%a' "$INSTALL_DIR/data" 2>/dev/null || echo '不可读')"
  if [ -f "$INSTALL_DIR/data/panel.db" ]; then
    if [ -r "$INSTALL_DIR/data/panel.db" ] && [ -n "$py_bin" ]; then
      if verify_sqlite_integrity "$INSTALL_DIR/data/panel.db" >/dev/null 2>&1; then
        db_state="正常（integrity_check=ok）"
      else
        db_state="异常（建议检查日志或从备份恢复）"
      fi
    else
      db_state="无读取权限（请使用管理员权限执行）"
    fi
  fi

  local acc_count="无权限读取"
  if [ -r "$INSTALL_DIR/data/accounts_vault.json" ] && [ -n "$py_bin" ]; then
    acc_count="$("$py_bin" - "$INSTALL_DIR/data/accounts_vault.json" 2>/dev/null <<'PYEOF' || echo "解析异常"
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as fp:
        data = json.load(fp)
    if isinstance(data, dict):
        items = data.get("accounts")
        print(f"{len(items) if isinstance(items, list) else len(data)} 个")
    elif isinstance(data, list):
        print(f"{len(data)} 个")
    else:
        print("0 个")
except Exception:
    print("解析异常")
PYEOF
    )"
  elif [ ! -f "$INSTALL_DIR/data/accounts_vault.json" ]; then
    acc_count="0 个（尚未添加账号）"
  fi

  local listen_state="未检测到监听"
  if collect_used_ports | grep -qx "$port"; then
    listen_state="正常监听（端口 ${port}）"
  fi

  local health health_state="无响应"
  health="$(curl -fsS --max-time 3 "http://127.0.0.1:${port}/api/health" 2>/dev/null || true)"
  if printf '%s' "$health" | grep -q '"ok": *true'; then
    health_state="正常响应（HTTP 200）"
  fi

  local c_cfg caddy_state="未安装或无配置"
  c_cfg="$(detect_host_caddy_file || true)"
  if [ -n "$c_cfg" ]; then
    if systemctl is-active --quiet caddy 2>/dev/null; then
      caddy_state="已检测到本机 Caddy（服务运行中）"
    else
      caddy_state="已检测到本机 Caddy（服务未启动）"
    fi
  fi

  local fw_state="未启用常见系统防火墙"
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "Status: active"; then
    fw_state="ufw 运行中"
  elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    fw_state="firewalld 运行中"
  fi
  if [ -n "${SAVED_FW_PORT:-}" ]; then
    fw_state="${fw_state}；本脚本已记录放行 TCP ${SAVED_FW_PORT}（${SAVED_FW_TOOL:-自动}）"
  fi

  printf '\n══════════════════════════════════════════════════════════\n'
  printf '  WorkBuddy 自动签到管理面板 · 脱敏排障体检报告\n'
  printf '  （已自动隐去密码、令牌、手机号、邮箱与通知密钥，可直接复制求助）\n'
  printf '══════════════════════════════════════════════════════════\n'
  printf '\n[1] 基础环境\n'
  printf '  生成时间    ：%s\n' "$now_ts"
  printf '  脚本版本    ：v%s（安装记录：v%s）\n' "$SCRIPT_VERSION" "${SAVED_SCRIPT_VERSION:-未知}"
  printf '  操作系统    ：%s（内核 %s）\n' "$(get_os_pretty)" "$(uname -r 2>/dev/null || echo '未知')"
  printf '  内存 / 磁盘 ：总内存 %s ｜ 根分区剩余 %s ｜ 数据目录占用 %s\n' "$(get_mem_summary)" "${disk_avail:-未知}" "${data_size_h:-未知}"
  printf '  运行环境    ：%s\n' "$venv_state"

  printf '\n[2] 安装与服务状态\n'
  printf '  安装目录    ：%s\n' "$INSTALL_DIR"
  printf '  系统服务    ：%s（状态：%s ｜ 开机自启：%s）\n' "$svc" "$svc_active" "$svc_enabled"
  printf '  核心程序    ：%s\n' "$core_state"
  printf '  权限与数据  ：data=%s ｜ install.conf=%s ｜ 数据库完整性：%s\n' "$data_perm" "$conf_perm" "$db_state"
  printf '  已登记账号数：%s（仅统计数量，不展示任何明细）\n' "$acc_count"

  printf '\n[3] 网络监听、反向代理与防火墙\n'
  printf '  监听配置    ：%s:%s（实际检测：%s）\n' "$bind" "$port" "$listen_state"
  printf '  本地健康探针：%s\n' "$health_state"
  printf '  反向代理配置：模式=%s ｜ 绑定域名=%s ｜ %s\n' "$caddy_mode" "${dom:-未绑定}" "$caddy_state"
  printf '  系统防火墙  ：%s\n' "$fw_state"

  printf '\n[4] 最近 20 条脱敏错误与关键服务日志\n'
  if ! command -v journalctl >/dev/null 2>&1; then
    printf '  （当前系统缺少 journalctl，跳过服务日志采集）\n'
  else
    local raw_logs=""
    raw_logs="$(journalctl -u "$svc" -n 80 --no-pager 2>/dev/null || true)"
    if [ -z "$raw_logs" ]; then
      printf '  （暂无可读取的后台服务日志，或当前用户权限不足）\n'
    elif [ -n "$py_bin" ]; then
      local py_sanitize=""
      IFS= read -r -d '' py_sanitize <<'PYEOF' || true
import json
import re
import sys

cfg_path, vault_path = sys.argv[1], sys.argv[2]
raw_lines = [ln.rstrip("\r\n") for ln in sys.stdin.read().splitlines() if ln.strip()]

# 采集需重点屏蔽的本地真实密文/账号串（绝不输出原文，仅用于精确替换擦除）
dynamic_secrets = set()
try:
    with open(cfg_path, "r", encoding="utf-8") as fp:
        cfg = json.load(fp)
    if isinstance(cfg, dict):
        notify = cfg.get("notify") or {}
        if isinstance(notify, dict):
            for k, v in notify.items():
                if k != "policy" and isinstance(v, str) and len(v.strip()) >= 6:
                    dynamic_secrets.add(v.strip())
except Exception:
    pass

try:
    with open(vault_path, "r", encoding="utf-8") as fp:
        vault = json.load(fp)
    if isinstance(vault, dict):
        if isinstance(vault.get("accounts"), list):
            items = vault["accounts"]
        else:
            items = []
            for k, v in vault.items():
                if isinstance(k, str) and len(k.strip()) >= 6:
                    dynamic_secrets.add(k.strip())
                if isinstance(v, dict):
                    items.append(v)
    elif isinstance(vault, list):
        items = vault
    else:
        items = []
    for acc in items:
        if not isinstance(acc, dict):
            continue
        for field in ("phone", "access_token", "refresh_token", "token", "email", "id"):
            val = acc.get(field)
            if isinstance(val, str) and len(val.strip()) >= 6:
                dynamic_secrets.add(val.strip())
except Exception:
    pass

err_pat = re.compile(r"(error|err|warn|fail|exception|traceback|critical|refused|denied|401|403|429|500|失败|异常|报错|失效|拒绝|超时)", re.I)
picked = [ln for ln in raw_lines if err_pat.search(ln)]
if not picked:
    picked = raw_lines[-20:]
else:
    picked = picked[-20:]

jwt_re = re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}")
kv_re = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|token|access_token|refresh_token|secret|sendkey|webhook|authorization|cookie|set-cookie|api_key|apikey|x-refresh-token|wb_panel_session)\b[\"']?\s*[:=]\s*[\"']?)([^\s\"'&,;}{]+)"
)
cn_pwd_re = re.compile(r"((?:初始登录密码|新管理员密码|随机管理员密码|管理员密码|INITIAL_PASSWORD)\s*[:：=]\s*)([^\s，,。；;）)]+)")
email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
phone_re = re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")
notify_url_re = re.compile(r"https?://[^\s\"']*(?:pushplus|bark|wxpusher|sctapi|qyapi|dingtalk|oapi)[^\s\"']*", re.I)
ipv4_re = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")


def mask_ip(match):
    ip = match.group(0)
    if ip in ("127.0.0.1", "0.0.0.0"):
        return ip
    a, b = int(match.group(1)), int(match.group(2))
    if a <= 255 and b <= 255:
        return f"{a}.{b}.*.*"
    return ip


def sanitize(line):
    out = line
    for sec in sorted(dynamic_secrets, key=len, reverse=True):
        if sec in out:
            out = out.replace(sec, "[已脱敏]")
    out = jwt_re.sub("[已脱敏令牌]", out)
    out = cn_pwd_re.sub(r"\1[已脱敏密码]", out)
    out = kv_re.sub(r"\1[已脱敏]", out)
    out = notify_url_re.sub("[已脱敏通知地址]", out)
    out = email_re.sub("[已脱敏邮箱]", out)
    out = phone_re.sub("[已脱敏手机号]", out)
    out = ipv4_re.sub(mask_ip, out)
    return out


for ln in picked:
    print("  " + sanitize(ln))
PYEOF
      printf '%s\n' "$raw_logs" | "$py_bin" -c "$py_sanitize" "$INSTALL_DIR/data/config.json" "$INSTALL_DIR/data/accounts_vault.json"
    else
      printf '%s\n' "$raw_logs" | tail -n 20 | sed -E 's/eyJ[A-Za-z0-9._-]+/[已脱敏令牌]/g; s/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/[已脱敏邮箱]/g; s/^/  /'
    fi
  fi
  printf '\n══════════════════════════════════════════════════════════\n'
}

do_backup_data() {
  require_root "--backup"
  need_state
  local ts out_file py_bin
  ts="$(date '+%Y%m%d-%H%M%S')"
  if [ -n "$BACKUP_OUT_VAL" ]; then
    out_file="$BACKUP_OUT_VAL"
  else
    out_file="/root/wb-checkin-backup-${ts}.tar.gz"
    if [ -e "$out_file" ]; then
      out_file="/root/wb-checkin-backup-${ts}-$$.tar.gz"
    fi
  fi
  if [ ! -d "$INSTALL_DIR/data" ]; then
    err "数据目录 ${INSTALL_DIR}/data 不存在，无需备份。"
    return 1
  fi
  if [ -d "$out_file" ]; then
    err "备份输出路径不能是目录：${out_file}"
    return 1
  fi

  # 严禁将备份输出放到安装目录或 data 目录内部，防止 tar 递归打包自身及卸载误删
  py_bin="$(pick_python_bin || true)"
  if [ -n "$py_bin" ]; then
    local path_chk=""
    if ! path_chk="$("$py_bin" - "$out_file" "$INSTALL_DIR" "$INSTALL_DIR/data" 2>&1 <<'PYEOF'
import os
import sys

out_p = os.path.realpath(os.path.abspath(sys.argv[1]))
inst_p = os.path.realpath(os.path.abspath(sys.argv[2]))
data_p = os.path.realpath(os.path.abspath(sys.argv[3]))
for label, base in (("数据目录", data_p), ("安装目录", inst_p)):
    if out_p == base or out_p.startswith(base + os.sep):
        print(f"备份输出路径位于{label}内部（{out_p}），可能导致递归打包自身或卸载误删，请改存到 /root 或 /tmp 等外部目录。")
        sys.exit(1)
PYEOF
    )"; then
      err "$path_chk"
      return 1
    fi
  else
    local abs_out
    abs_out="$(readlink -m "$out_file" 2>/dev/null || printf '%s' "$out_file")"
    case "$abs_out" in
      "$INSTALL_DIR"|"$INSTALL_DIR"/*)
        err "备份输出路径不能位于安装目录（${INSTALL_DIR}）内部，请改存到 /root 等外部目录。"
        return 1
        ;;
    esac
  fi

  # 打包前检查目标目录与临时目录剩余磁盘空间（至少预留数据大小 2 倍 + 10 兆安全余量）
  local out_dir check_dir data_kb need_kb avail_out_kb avail_tmp_kb
  out_dir="$(dirname "$out_file")"
  check_dir="$out_dir"
  while [ ! -d "$check_dir" ] && [ "$check_dir" != "/" ] && [ "$check_dir" != "." ]; do
    check_dir="$(dirname "$check_dir")"
  done
  [ -d "$check_dir" ] || check_dir="/"
  data_kb="$(du -sk "$INSTALL_DIR/data" 2>/dev/null | awk '{print $1}' || echo 0)"
  if ! [[ "$data_kb" =~ ^[0-9]+$ ]]; then data_kb=0; fi
  need_kb=$(( data_kb * 2 + 10240 ))
  avail_out_kb="$(df -Pk "$check_dir" 2>/dev/null | awk 'NR==2{print $4}' || true)"
  if [[ "$avail_out_kb" =~ ^[0-9]+$ ]] && [ "$avail_out_kb" -lt "$need_kb" ]; then
    err "备份目标分区可用空间不足（当前约 $((avail_out_kb / 1024)) 兆，预计至少需要 $((need_kb / 1024)) 兆），请清理磁盘或更换输出路径。"
    return 1
  fi
  avail_tmp_kb="$(df -Pk /tmp 2>/dev/null | awk 'NR==2{print $4}' || true)"
  if [[ "$avail_tmp_kb" =~ ^[0-9]+$ ]] && [ "$avail_tmp_kb" -lt "$need_kb" ]; then
    err "系统临时分区 /tmp 可用空间不足（当前约 $((avail_tmp_kb / 1024)) 兆，预计至少需要 $((need_kb / 1024)) 兆），请先清理磁盘空间。"
    return 1
  fi

  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将生成一致性数据热备份并打包到：${out_file}（权限 600）"
    return 0
  fi

  mkdir -p "$out_dir"

  local stage
  stage="$(mktemp -d)"
  TEMP_STAGE_DIR="$stage"
  cp -a "$INSTALL_DIR/data" "$stage/data"

  # 若存在本地数据库文件，使用 SQLite 在线备份 API 生成一致性快照，避免热打包时事务写半截
  if [ -f "$INSTALL_DIR/data/panel.db" ]; then
    if [ -n "$py_bin" ]; then
      rm -f "$stage/data/panel.db" "$stage/data/panel.db-wal" "$stage/data/panel.db-shm" "$stage/data/panel.db-journal"
      if ! "$py_bin" - "$INSTALL_DIR/data/panel.db" "$stage/data/panel.db" <<'PYEOF'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=10)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PYEOF
      then
        cleanup_temp_stage
        die "生成本地数据库一致性快照失败，请检查数据库文件是否损坏或被异常占用。"
      fi
      chmod 600 "$stage/data/panel.db" 2>/dev/null || true
    fi
  fi

  local tar_items=(data)
  if [ -f "$INSTALL_DIR/install.conf" ]; then
    cp -a "$INSTALL_DIR/install.conf" "$stage/install.conf"
    tar_items+=(install.conf)
  fi

  (
    umask 077
    tar -czf "$out_file" -C "$stage" "${tar_items[@]}"
  )
  chmod 600 "$out_file"
  cleanup_temp_stage

  local sz
  sz="$(du -h "$out_file" 2>/dev/null | awk '{print $1}' || echo '未知大小')"
  ok "账号令牌库、设置与运行记录已完成一致性热备份：${out_file}（大小 ${sz}，权限 600）"
  warn "备份包内含明文账号令牌，请妥善保管，切勿上传到公开网盘或代码仓库！"
}

do_restore_data() {
  require_root "--restore"
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local port="${SAVED_PORT:-$DEFAULT_PORT}"
  local src_file="$RESTORE_FILE_VAL"

  if [ -z "$src_file" ]; then
    if [ "$ASSUME_YES" = "1" ] || ! has_tty; then
      die "非交互模式执行恢复时，请通过 --restore <备份包路径> 指定备份文件。"
    fi
    local -a candidates=()
    local f
    while IFS= read -r f; do
      if [ -n "$f" ]; then candidates+=("$f"); fi
    done < <(find /root -maxdepth 1 -type f -name 'wb-checkin-backup-*.tar.gz' -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n 10 | awk '{sub(/^[^ ]+ /, ""); print}' || true)

    if [ "${#candidates[@]}" -gt 0 ]; then
      printf '\n  %s检测到以下本机备份包（按时间从新到旧排列）：%s\n' "$C_BOLD" "$C_RESET" >&2
      local idx=1
      for f in "${candidates[@]}"; do
        local sz
        sz="$(du -h "$f" 2>/dev/null | awk '{print $1}' || echo '?')"
        printf '    %s%d)%s %s %s(%s)%s\n' "$C_CYAN" "$idx" "$C_RESET" "$f" "$C_DIM" "$sz" "$C_RESET" >&2
        idx=$((idx + 1))
      done
      local pick_in
      pick_in="$(ask_text "请输入要恢复的编号 [1-${#candidates[@]}]，或直接粘贴任意备份包绝对路径（留空取消）" "")"
      if [ -z "$pick_in" ]; then
        info "已取消恢复。"
        return 0
      fi
      if [[ "$pick_in" =~ ^[0-9]+$ ]] && [ "$pick_in" -ge 1 ] && [ "$pick_in" -le "${#candidates[@]}" ]; then
        src_file="${candidates[$((pick_in - 1))]}"
      else
        src_file="$pick_in"
      fi
    else
      src_file="$(ask_text "未在 /root 下找到默认备份包，请粘贴备份包绝对路径（留空取消）" "")"
      if [ -z "$src_file" ]; then
        info "已取消恢复。"
        return 0
      fi
    fi
  fi

  if [ ! -f "$src_file" ] || [ ! -r "$src_file" ]; then
    die "备份文件不存在或无法读取：${src_file}"
  fi

  local py_bin
  py_bin="$(pick_python_bin || true)"
  [ -n "$py_bin" ] || die "缺少 Python 环境，无法安全校验备份包。"

  local stage
  stage="$(mktemp -d)"
  TEMP_STAGE_DIR="$stage"

  # 严格校验归档并仅提取 data/ 目录（防路径穿越、防软链攻击，且不覆盖本机 install.conf）
  local extract_msg=""
  if ! extract_msg="$("$py_bin" - "$src_file" "$stage" 2>&1 <<'PYEOF'
import os
import posixpath
import sys
import tarfile

archive_path, out_root = sys.argv[1], os.path.abspath(sys.argv[2])
extracted_files = 0
has_core = False
core_names = {"config.json", "accounts_vault.json", "panel.db"}

try:
    tf = tarfile.open(archive_path, "r:*")
except Exception as exc:
    print(f"备份文件不是有效的压缩归档：{exc}")
    sys.exit(1)

with tf:
    members = tf.getmembers()
    if not members:
        print("备份压缩包为空")
        sys.exit(1)
    for m in members:
        raw_name = m.name.replace("\\", "/")
        if raw_name.startswith("/"):
            print(f"备份包包含非法绝对路径：{m.name}")
            sys.exit(1)
        if ".." in [p for p in raw_name.split("/") if p]:
            print(f"备份包存在目录穿越风险：{m.name}")
            sys.exit(1)
        # 直接使用 posixpath.normpath（严禁 lstrip("./") 按字符集剥离前导点导致 ../ 绕过）
        norm = posixpath.normpath(raw_name)
        if norm in ("", "."):
            continue
        if norm == ".." or norm.startswith("../") or "/../" in f"/{norm}/":
            print(f"备份包存在目录穿越风险：{m.name}")
            sys.exit(1)
        if m.issym() or m.islnk() or m.ischr() or m.isblk() or m.isfifo():
            print(f"备份包包含不安全的链接或设备节点：{m.name}")
            sys.exit(1)
        # 仅恢复 data/ 目录内容，跳过 install.conf 以免覆盖当前服务器的端口和域名配置
        if norm != "data" and not norm.startswith("data/"):
            continue
        target = os.path.abspath(os.path.join(out_root, norm))
        if target != out_root and not target.startswith(out_root + os.sep):
            print(f"目标路径越界：{m.name}")
            sys.exit(1)
        if m.isdir():
            os.makedirs(target, exist_ok=True)
        elif m.isfile():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src_fp = tf.extractfile(m)
            if src_fp is None:
                continue
            with src_fp, open(target, "wb") as dst_fp:
                while True:
                    chunk = src_fp.read(65536)
                    if not chunk:
                        break
                    dst_fp.write(chunk)
            extracted_files += 1
            if os.path.basename(target) in core_names:
                has_core = True

if extracted_files == 0 or not os.path.isdir(os.path.join(out_root, "data")):
    print("备份包中未找到有效的 data/ 面板数据目录，已拒绝恢复")
    sys.exit(1)
print(f"OK:{extracted_files}:{'core' if has_core else 'plain'}")
PYEOF
  )"; then
    cleanup_temp_stage
    die "备份包安全校验失败：${extract_msg:-归档损坏}"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    cleanup_temp_stage
    info "[预演] 备份包校验通过，将停服、快照原数据、恢复 data/ 并重启核验健康状态"
    return 0
  fi

  if [ "$ASSUME_YES" != "1" ]; then
    warn "恢复操作将覆盖当前账号令牌库、设置与历史运行记录（当前端口与域名配置保持不变）。"
    warn "脚本会自动为现有数据做临时快照，若恢复后启动失败会自动回滚。"
    ask_yn "确认从备份包「${src_file}」恢复数据？" "n" "1" || {
      cleanup_temp_stage
      info "已取消恢复。"
      return 0
    }
  fi

  # 收紧待恢复目录权限，彻底清理待恢复快照中可能携带的旧 WAL/SHM/JOURNAL 临时文件并做数据库完整性预检
  chmod 700 "$stage/data"
  find "$stage/data" -type d -exec chmod 700 {} + 2>/dev/null || true
  find "$stage/data" -type f -exec chmod 600 {} + 2>/dev/null || true
  rm -f "$stage/data/panel.db-wal" "$stage/data/panel.db-shm" "$stage/data/panel.db-journal"
  if [ -f "$stage/data/panel.db" ]; then
    if ! verify_sqlite_integrity "$stage/data/panel.db"; then
      cleanup_temp_stage
      die "备份包内的本地数据库文件已损坏，已拒绝恢复（当前数据与运行服务不受任何影响）。"
    fi
  fi

  local rollback_dir="$INSTALL_DIR/data.before-restore.$$"
  info "正在安全停止服务 ${svc} 并切换数据目录..."
  systemctl stop "$svc" 2>/dev/null || true
  rm -rf "$rollback_dir"
  if [ -d "$INSTALL_DIR/data" ]; then
    mv "$INSTALL_DIR/data" "$rollback_dir"
  fi
  mv "$stage/data" "$INSTALL_DIR/data"
  # 切换后再次彻底清理无关的旧 WAL/SHM/JOURNAL，严防 SQLite 重放脏 WAL 导致新库损坏
  rm -f "$INSTALL_DIR/data/panel.db-wal" "$INSTALL_DIR/data/panel.db-shm" "$INSTALL_DIR/data/panel.db-journal"
  cleanup_temp_stage

  info "正在重新启动服务 ${svc} 并做健康与数据库完整性核验..."
  systemctl reset-failed "$svc" 2>/dev/null || true
  local restore_ok=1
  if ! systemctl restart "$svc" || ! verify_panel_health "$port"; then
    restore_ok=0
  elif [ -f "$INSTALL_DIR/data/panel.db" ] && ! verify_sqlite_integrity "$INSTALL_DIR/data/panel.db"; then
    restore_ok=0
  fi

  if [ "$restore_ok" = "0" ]; then
    warn "恢复后服务健康探针或数据库完整性核验未通过，正在自动回滚到恢复前的数据..."
    systemctl stop "$svc" 2>/dev/null || true
    rm -rf "$INSTALL_DIR/data"
    if [ -d "$rollback_dir" ]; then
      mv "$rollback_dir" "$INSTALL_DIR/data"
    fi
    systemctl reset-failed "$svc" 2>/dev/null || true
    systemctl restart "$svc" 2>/dev/null || true
    if verify_panel_health "$port"; then
      ok "已自动回滚到恢复前的原始数据并恢复服务"
    else
      err "回滚后服务仍异常，请查看后台日志。"
    fi
    return 1
  fi

  rm -rf "$rollback_dir" 2>/dev/null || true
  ok "已成功从备份包恢复全部账号数据与运行记录，服务健康与数据库完整性（integrity_check=ok）全部通过！"
  info "提示：管理员登录密码也已随备份包一并还原；若忘记旧密码，可在菜单中选「重置网页管理员密码」。"
}

do_reset_password() {
  require_root "--reset-password"
  need_state
  local new_pwd="$RESET_PWD_VAL"
  if [ -z "$new_pwd" ] && [ "$ASSUME_YES" != "1" ] && has_tty; then
    new_pwd="$(ask_text "请输入新的管理员密码（8–128 位，直接回车自动生成随机强密码）" "")"
  fi
  if [ -z "$new_pwd" ]; then
    local py_bin
    py_bin="$(pick_python_bin || true)"
    [ -n "$py_bin" ] || die "缺少 Python 环境，无法生成随机密码。"
    new_pwd="$("$py_bin" -c 'import secrets; print(secrets.token_urlsafe(14))')"
  fi
  if [ "${#new_pwd}" -lt 8 ] || [ "${#new_pwd}" -gt 128 ]; then
    err "密码长度必须在 8 到 128 位之间，重置已取消。"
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
  FW_PORT="${SAVED_FW_PORT:-}"
  FW_TOOL="${SAVED_FW_TOOL:-}"
  if [ "$APP_REPO_GIVEN" = "0" ] && [ -n "${SAVED_APP_REPO:-}" ]; then
    APP_REPO="$SAVED_APP_REPO"
  fi
  if [ "$APP_REF_GIVEN" = "0" ] && [ -n "${SAVED_APP_REF:-}" ]; then
    APP_REF="$SAVED_APP_REF"
  fi

  info "开始带健康门禁的原地升级（账号与日志目录 ${INSTALL_DIR}/data 完整保留）..."
  sync_app_code

  local upgrade_ok=1
  if ! setup_python_venv; then
    upgrade_ok=0
  elif [ "$DRY_RUN" != "1" ] && ! systemctl restart "${SERVICE_NAME}"; then
    err "重启服务 ${SERVICE_NAME} 失败。"
    upgrade_ok=0
  elif ! verify_panel_health "$PANEL_PORT"; then
    upgrade_ok=0
  fi

  if [ "$upgrade_ok" = "0" ]; then
    warn "新版启动或健康检查未通过，正在自动回滚到上一版本..."
    STAGED_INSTALLER=""
    if [ -d "$INSTALL_DIR/app.prev" ]; then
      rm -rf "$INSTALL_DIR/app"
      mv "$INSTALL_DIR/app.prev" "$INSTALL_DIR/app"
      systemctl reset-failed "${SERVICE_NAME}" 2>/dev/null || true
      systemctl restart "${SERVICE_NAME}" 2>/dev/null || true
      if verify_panel_health "$PANEL_PORT"; then
        ok "已自动回滚至上一版本并恢复服务"
      else
        err "回滚后服务仍异常，请查看后台日志"
      fi
    fi
    return 1
  fi

  if [ "$DRY_RUN" != "1" ]; then
    rm -rf "$INSTALL_DIR/app.prev" 2>/dev/null || true
  fi
  save_state_file
  ok "升级完成，全部健康核验通过！"
}

do_uninstall() {
  require_root "--uninstall"
  need_state
  local svc="${SAVED_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  local caddy_cfg="${SAVED_CADDY_FILE:-}"
  local fw_port="${SAVED_FW_PORT:-}"
  local fw_tool="${SAVED_FW_TOOL:-}"
  local unit_file="/etc/systemd/system/${svc}.service"

  if [ "$ASSUME_YES" != "1" ]; then
    ask_yn "确认停止并卸载服务「${svc}」（默认会保留你的账号数据目录）？" "n" "1" || {
      info "已取消卸载。"
      return 0
    }
  fi

  info "正在停止并移除后台服务 ${svc}..."
  if [ "$DRY_RUN" = "1" ]; then
    info "[预演] 将停用并删除 ${unit_file}、移除程序与独立运行环境"
  else
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "$unit_file"
    systemctl daemon-reload
    if [ -L "$SHORTCUT_BIN" ]; then
      local expected_script raw_link target_link
      expected_script="$(readlink -f "$INSTALL_DIR/install.sh" 2>/dev/null || printf '%s' "$INSTALL_DIR/install.sh")"
      raw_link="$(readlink "$SHORTCUT_BIN" 2>/dev/null || true)"
      target_link="$(readlink -f "$SHORTCUT_BIN" 2>/dev/null || true)"
      # 严格核对软链确实指向当前安装目录下的 install.sh 才删除，绝不误删指向他处的文件
      if [ "$target_link" = "$expected_script" ] || [ "$raw_link" = "$INSTALL_DIR/install.sh" ]; then
        rm -f "$SHORTCUT_BIN"
      fi
    fi
    ok "已移除系统服务 ${svc}"
  fi

  if [ -n "$caddy_cfg" ]; then
    remove_host_caddy_domain "$caddy_cfg" "$svc"
  fi
  if [ -n "$fw_port" ]; then
    close_local_firewall_port "$fw_port" "$fw_tool"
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
      info "[预演] 将保留数据目录 ${INSTALL_DIR}/data，仅删除程序与独立运行环境"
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
  if [ "$SERVICE_NAME_GIVEN" = "0" ] && [ -n "${SAVED_SERVICE_NAME:-}" ]; then
    SERVICE_NAME="$SAVED_SERVICE_NAME"
  fi
  if [ "$PANEL_PORT_GIVEN" = "0" ] && [ -n "${SAVED_PORT:-}" ]; then
    PANEL_PORT="$SAVED_PORT"
  fi
  if [ "$BIND_ADDR_GIVEN" = "0" ] && [ -n "${SAVED_BIND:-}" ]; then
    BIND_ADDR="$SAVED_BIND"
  fi
  if [ "$NO_DOMAIN" != "1" ] && [ "$DOMAIN_GIVEN" = "0" ] && [ -n "${SAVED_DOMAIN:-}" ]; then
    DOMAIN="$SAVED_DOMAIN"
  fi
  if [ "$CADDY_MODE_GIVEN" = "0" ] && [ -n "${SAVED_CADDY_MODE:-}" ]; then
    CADDY_MODE="$SAVED_CADDY_MODE"
  fi
  if [ -n "${SAVED_CADDY_FILE:-}" ]; then
    CADDY_FILE="$SAVED_CADDY_FILE"
  fi
  if [ "$APP_REPO_GIVEN" = "0" ] && [ -n "${SAVED_APP_REPO:-}" ]; then
    APP_REPO="$SAVED_APP_REPO"
  fi
  if [ "$APP_REF_GIVEN" = "0" ] && [ -n "${SAVED_APP_REF:-}" ]; then
    APP_REF="$SAVED_APP_REF"
  fi
}

wizard_quick_install() {
  printf '\n  %s[一键极速安装]%s 无需域名，自动挑空闲端口、自动装环境并放行防火墙。\n\n' "$C_BOLD" "$C_RESET" >&2
  prefill_from_saved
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
  prefill_from_saved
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
  local d_in p_in dom_in dom_prompt pwd_in
  d_in="$(ask_text "安装目录" "$INSTALL_DIR")"
  validate_abs_dir "$d_in"
  INSTALL_DIR="$(normalize_abs_dir "$d_in")"
  p_in="$(ask_text "面板监听端口（填 auto 自动避让占用）" "${PANEL_PORT:-auto}")"
  validate_port "$p_in"
  PANEL_PORT="$p_in"
  if [ -n "$DOMAIN" ]; then
    dom_prompt="绑定域名（直接回车保持当前域名，输入 none 可解绑旧域名）"
  else
    dom_prompt="绑定域名（不绑请直接回车）"
  fi
  dom_in="$(ask_text "$dom_prompt" "$DOMAIN")"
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
    if ask_yn "这个域名是不是套了 CDN 代理（例如 Cloudflare 小黄云）？" "n" "0"; then
      SKIP_DNS_CHECK=1
    fi
    NO_DOMAIN=0
    CADDY_MODE="auto"
    BIND_ADDR="127.0.0.1"
    BIND_ADDR_GIVEN=1
  fi
  pwd_in="$(ask_text "自定义管理员密码（8–128 位，留空自动生成或沿用旧密码）" "")"
  if [ -n "$pwd_in" ]; then
    validate_password_len "$pwd_in" "管理员密码"
    INIT_PASSWORD="$pwd_in"
  fi
  execute_install_pipeline
}

menu_reset_password() {
  RESET_PWD_VAL=""
  do_reset_password
}

menu_backup_data() {
  BACKUP_OUT_VAL=""
  do_backup_data
}

menu_restore_data() {
  RESTORE_FILE_VAL=""
  do_restore_data
}

# 在隔离子 shell 中执行菜单动作：单次报错、参数输错或按 Ctrl+C 绝不导致整个管理菜单闪退
run_menu_action() {
  local action_fn="$1"
  local dir_handoff rc=0
  dir_handoff="$(mktemp)"
  trap ':' INT
  set +e
  (
    set -euo pipefail
    trap on_signal INT TERM
    trap cleanup_temp_stage EXIT
    "$action_fn"
    printf '%s' "$INSTALL_DIR" > "$dir_handoff"
  )
  rc=$?
  set -e
  trap on_signal INT TERM
  if [ "$rc" -eq 0 ] && [ -s "$dir_handoff" ]; then
    local new_dir
    new_dir="$(cat "$dir_handoff" 2>/dev/null || true)"
    if [ -n "$new_dir" ]; then
      INSTALL_DIR="$new_dir"
    fi
  elif [ "$rc" -eq 130 ]; then
    warn "当前操作已被中断，已安全返回管理菜单。"
  elif [ "$rc" -ne 0 ]; then
    warn "本次操作未完成（原因见上方提示），已安全留在管理菜单中。"
  fi
  rm -f "$dir_handoff" 2>/dev/null || true
}

run_interactive_menu() {
  while true; do
    local is_installed=0
    if [ -f "$INSTALL_DIR/install.conf" ]; then
      is_installed=1
      SAVED_SERVICE_NAME=""; SAVED_PORT=""; SAVED_BIND=""; SAVED_DOMAIN=""; SAVED_CADDY_FILE=""
      SAVED_FW_PORT=""; SAVED_FW_TOOL=""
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
        1) run_menu_action wizard_quick_install; pause_menu ;;
        2) run_menu_action wizard_domain_install; pause_menu ;;
        3) run_menu_action wizard_custom_install; pause_menu ;;
        4) run_menu_action do_env_check; pause_menu ;;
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
      printf '    %s8)%s 备份账号数据与配置 %s（热备份打包，权限 600）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s9)%s 从备份恢复账号与配置 %s（支持选包恢复，失败自动回滚）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '   %s10)%s 生成脱敏排障体检报告 %s（不含密码令牌，方便复制求助）%s\n' "$C_CYAN" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '   %s11)%s 卸载本面板 %s（默认保留账号数据）%s\n' "$C_RED" "$C_RESET" "$C_DIM" "$C_RESET" >&2
      printf '    %s0)%s 退出菜单\n' "$C_DIM" "$C_RESET" >&2
      printf '  ────────────────────────────────────────────────────────\n' >&2

      local pick=""
      printf '  请输入数字序号 [0-11]: ' >&2
      if ! read_line_tty pick; then
        printf '\n' >&2
        info "输入已结束，已退出管理菜单。"
        exit 0
      fi
      pick="$(printf '%s' "$pick" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
      case "$pick" in
        1) run_menu_action do_status; pause_menu ;;
        2) do_live_logs || true ;;
        3) run_menu_action do_restart_service; pause_menu ;;
        4) run_menu_action do_stop_service; pause_menu ;;
        5) run_menu_action wizard_custom_install; pause_menu ;;
        6) run_menu_action menu_reset_password; pause_menu ;;
        7) run_menu_action do_upgrade; pause_menu ;;
        8) run_menu_action menu_backup_data; pause_menu ;;
        9) run_menu_action menu_restore_data; pause_menu ;;
        10) run_menu_action do_diagnose; pause_menu ;;
        11) run_menu_action do_uninstall; pause_menu ;;
        0|q|Q|exit) info "已退出管理菜单（随时输入 wbcheckin 可重新打开）。"; exit 0 ;;
        *) warn "无效选项「$pick」，请输入 0 到 11 之间的数字。" ;;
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
      --diagnose) DO_DIAGNOSE=1; shift ;;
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
      --backup)
        DO_BACKUP=1
        if [ "$#" -ge 2 ] && [[ "$2" != -* ]]; then
          BACKUP_OUT_VAL="$2"; shift 2
        else
          shift
        fi
        ;;
      --restore)
        DO_RESTORE=1
        if [ "$#" -ge 2 ] && [[ "$2" != -* ]]; then
          RESTORE_FILE_VAL="$2"; shift 2
        else
          shift
        fi
        ;;
      --dir)
        [ "$#" -ge 2 ] || die "--dir 缺少路径参数"
        validate_abs_dir "$2"
        INSTALL_DIR="$(normalize_abs_dir "$2")"; INSTALL_DIR_GIVEN=1; shift 2 ;;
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
        validate_password_len "$INIT_PASSWORD" "--password 密码"
        CLI_INSTALL_DIRECT=1; shift 2 ;;
      --repo)
        [ "$#" -ge 2 ] || die "--repo 缺少仓库参数"
        APP_REPO="$2"; APP_REPO_GIVEN=1; shift 2 ;;
      --ref)
        [ "$#" -ge 2 ] || die "--ref 缺少分支或标签参数"
        APP_REF="$2"; APP_REF_GIVEN=1; shift 2 ;;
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

  # 只读查询、体检、备份、恢复、重置密码与卸载绝不触发自动安装系统依赖
  case "${DO_STATUS}${DO_DIAGNOSE}${DO_UNINSTALL}${DO_RESET_PWD}${DO_BACKUP}${DO_RESTORE}" in *1*) AUTO_DEPS=0 ;; esac

  if [ "$DO_STATUS" = "1" ]; then do_status; exit 0; fi
  if [ "$DO_DIAGNOSE" = "1" ]; then do_diagnose; exit 0; fi
  if [ "$DO_BACKUP" = "1" ]; then do_backup_data; exit 0; fi
  if [ "$DO_RESTORE" = "1" ]; then do_restore_data; exit 0; fi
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
