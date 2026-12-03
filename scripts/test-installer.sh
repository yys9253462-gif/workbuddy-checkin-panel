#!/usr/bin/env bash
# WorkBuddy 自动签到面板 · 一键安装脚本全量自动化回归套件（含虚拟终端交互菜单测试，仅在测试机运行）
set -euo pipefail

SRC_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
INSTALLER="$SRC_DIR/install.sh"
STAMP="$$"
TEST_DIR="/opt/wb-panel-test-${STAMP}"
TEST_SVC="wb-panel-test-${STAMP}"
MENU_DIR="/opt/wb-panel-menu-${STAMP}"
MENU_SVC="wb-panel-menu-${STAMP}"
TEST_PASS="TestPass_2026!"
NEW_PASS="NewPass_2026_OK!"
PWN_MARKER="/tmp/wb_pwned_${STAMP}"

PASS=0
FAIL=0

pass() { PASS=$((PASS + 1)); printf '  [通过] %s\n' "$*"; }
fail() { FAIL=$((FAIL + 1)); printf '  [失败] %s\n' "$*"; }

cleanup() {
  local svc
  for svc in "$TEST_SVC" "$MENU_SVC"; do
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "/etc/systemd/system/${svc}.service"
  done
  systemctl daemon-reload 2>/dev/null || true
  rm -rf "$TEST_DIR" "$MENU_DIR" "$PWN_MARKER" "/tmp/wb_inst_${STAMP}.log" "/tmp/wb_upg_${STAMP}.log" "/tmp/wb_menu_${STAMP}.log"
}
trap cleanup EXIT

printf '=== 开始运行一键安装脚本全量回归套件（CLI + 交互菜单，测试标识：%s） ===\n' "$STAMP"

# 1. 语法检查
if bash -n "$INSTALLER"; then pass "bash -n 语法检查"; else fail "bash -n 语法检查"; fi

# 2. 帮助输出
if bash "$INSTALLER" --help 2>&1 | grep -qF -e "wbcheckin"; then
  pass "--help 包含新手菜单与快捷命令说明"
else
  fail "--help 缺少关键说明"
fi

# 3. 参数拼写纠错
out="$(bash "$INSTALLER" --unstall 2>&1 || true)"
if printf '%s' "$out" | grep -qF -e "--uninstall"; then
  pass "拼错参数 --unstall 给出 --uninstall 纠错建议"
else
  fail "拼错参数 --unstall 未给出预期提示：$out"
fi

out2="$(bash "$INSTALLER" uninstall 2>&1 || true)"
if printf '%s' "$out2" | grep -qF -e "--uninstall"; then
  pass "漏写横杠 uninstall 给出 --uninstall 纠错建议"
else
  fail "漏写横杠 uninstall 未给出预期提示：$out2"
fi

# 4. 非法参数快速拦截
for bad_args in "--port 99" "--caddy-mode bogus" "--dir relative/path" "--domain bad_domain"; do
  # shellcheck disable=SC2086
  if bash "$INSTALLER" --yes $bad_args >/dev/null 2>&1; then
    fail "非法参数未被拦截：$bad_args"
  else
    pass "非法参数已拦截：$bad_args"
  fi
done

# 5. dry-run 无副作用
if bash "$INSTALLER" --dry-run --yes --dir "$TEST_DIR" --service-name "$TEST_SVC" --source-dir "$SRC_DIR" --port auto --no-domain >/dev/null 2>&1 \
   && [ ! -d "$TEST_DIR" ] && [ ! -f "/etc/systemd/system/${TEST_SVC}.service" ]; then
  pass "--dry-run 预演零副作用"
else
  fail "--dry-run 产生了意外文件或失败"
fi

# 6. 非交互模式真实隔离安装
if bash "$INSTALLER" --yes --dir "$TEST_DIR" --service-name "$TEST_SVC" --source-dir "$SRC_DIR" \
     --port auto --bind 127.0.0.1 --no-domain --password "$TEST_PASS" >/tmp/wb_inst_${STAMP}.log 2>&1; then
  pass "非交互隔离安装执行成功"
else
  fail "非交互隔离安装失败（尾行：$(tail -n 12 /tmp/wb_inst_${STAMP}.log | tr '\n' ' ')）"
fi

PORT="$(awk -F= '/^SAVED_PORT=/{print $2}' "$TEST_DIR/install.conf" 2>/dev/null || true)"
if [[ "$PORT" =~ ^[0-9]+$ ]]; then
  pass "状态文件正确记录自动分配端口：$PORT"
else
  fail "无法从状态文件读取端口：$PORT"
fi

# 7. 权限检查
conf_perm="$(stat -c '%a' "$TEST_DIR/install.conf" 2>/dev/null || echo '')"
data_perm="$(stat -c '%a' "$TEST_DIR/data" 2>/dev/null || echo '')"
if [ "$conf_perm" = "600" ] && [ "$data_perm" = "700" ]; then
  pass "敏感目录与状态文件权限收敛（data=700, install.conf=600）"
else
  fail "权限不符合预期（data=$data_perm, install.conf=$conf_perm）"
fi

# 8. 真实健康接口与登录鉴权检查
health="$(curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null || true)"
if printf '%s' "$health" | grep -q '"ok": *true'; then
  pass "健康探针 /api/health 返回正常"
else
  fail "健康探针返回异常：$health"
fi

login_code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${PORT}/api/auth/login" \
  -H "Content-Type: application/json" -d "{\"password\":\"${TEST_PASS}\"}")"
if [ "$login_code" = "200" ]; then
  pass "初始密码真实 HTTP 登录返回 200"
else
  fail "初始密码真实 HTTP 登录失败（HTTP $login_code）"
fi

# 9. 自存脚本自我定位（不传 --dir）
status_out="$(bash "$TEST_DIR/install.sh" --status 2>&1 || true)"
if printf '%s' "$status_out" | grep -qF -e "$TEST_SVC" && printf '%s' "$status_out" | grep -qF -e "正常响应"; then
  pass "自存脚本不带 --dir 自动定位并完成 --status 检测"
else
  fail "自存脚本 --status 异常：$status_out"
fi

# 10. 配置文件代码注入免疫验证
printf '\nEVIL=$(touch %s)\n' "$PWN_MARKER" >> "$TEST_DIR/install.conf"
bash "$TEST_DIR/install.sh" --status >/dev/null 2>&1 || true
if [ ! -f "$PWN_MARKER" ]; then
  pass "install.conf 白名单解析免疫命令注入"
else
  fail "发生配置文件命令注入！"
fi

# 11. 原地升级
if bash "$TEST_DIR/install.sh" --upgrade --yes --source-dir "$SRC_DIR" >/tmp/wb_upg_${STAMP}.log 2>&1; then
  pass "--upgrade 带健康门禁升级通过"
else
  fail "--upgrade 失败（尾行：$(tail -n 10 /tmp/wb_upg_${STAMP}.log | tr '\n' ' ')）"
fi

# 12. 重置密码后旧密码失效、新密码可用
if bash "$TEST_DIR/install.sh" --reset-password "$NEW_PASS" >/dev/null 2>&1; then
  old_code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${PORT}/api/auth/login" \
    -H "Content-Type: application/json" -d "{\"password\":\"${TEST_PASS}\"}")"
  new_code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${PORT}/api/auth/login" \
    -H "Content-Type: application/json" -d "{\"password\":\"${NEW_PASS}\"}")"
  if [ "$old_code" = "401" ] && [ "$new_code" = "200" ]; then
    pass "--reset-password 生效（旧密码 401，新密码 200）"
  else
    fail "--reset-password 验证异常（旧=$old_code 新=$new_code）"
  fi
else
  fail "--reset-password 执行失败"
fi

# 13. 默认卸载保留数据 + 重装恢复 + 彻底清空卸载
printf 'keep-marker\n' > "$TEST_DIR/data/keep_check.txt"
if bash "$TEST_DIR/install.sh" --uninstall --yes >/dev/null 2>&1 \
   && [ ! -f "/etc/systemd/system/${TEST_SVC}.service" ] \
   && [ -f "$TEST_DIR/data/keep_check.txt" ]; then
  pass "默认卸载已清理服务并完整保留 data/ 数据目录"
else
  fail "默认卸载未按预期保留 data/ 或残留服务文件"
fi

if bash "$INSTALLER" --yes --dir "$TEST_DIR" --service-name "$TEST_SVC" --source-dir "$SRC_DIR" \
     --port auto --bind 127.0.0.1 --no-domain >/dev/null 2>&1 \
   && [ -f "$TEST_DIR/data/keep_check.txt" ] \
   && bash "$TEST_DIR/install.sh" --uninstall --yes --purge >/dev/null 2>&1 \
   && [ ! -d "$TEST_DIR" ] \
   && [ ! -f "/etc/systemd/system/${TEST_SVC}.service" ]; then
  pass "重装数据恢复 + --purge 彻底卸载零残留"
else
  fail "重装恢复或 --purge 彻底卸载失败"
fi

# 14. 真实虚拟终端（PTY）新手交互式主菜单端到端验证：
#     选 4(环境自检) → 回车 → 选 1(一键极速安装) → 回车 → 选 1(查看状态) → 回车 → 选 3(重启服务) → 回车 → 选 8(备份数据) → 回车 → 选 9(卸载: 中文回答「是」+「是」彻底清空) → 回车 → 选 0(退出)
if command -v script >/dev/null 2>&1; then
  before_bak="$(ls -1 /root/wb-checkin-backup-*.tar.gz 2>/dev/null || true)"
  menu_cmd="bash '$INSTALLER' --menu --dir '$MENU_DIR' --service-name '$MENU_SVC' --source-dir '$SRC_DIR'"
  if printf '4\n\n1\n\n1\n\n3\n\n8\n\n9\n是\n是\n\n0\n' | timeout 180 script -qec "$menu_cmd" /dev/null >/tmp/wb_menu_${STAMP}.log 2>&1; then
    menu_out="$(cat /tmp/wb_menu_${STAMP}.log)"
    if printf '%s' "$menu_out" | grep -qF -e "服务器环境自检结果" \
       && printf '%s' "$menu_out" | grep -qF -e "安装完成" \
       && printf '%s' "$menu_out" | grep -qF -e "本地健康探针：正常响应" \
       && printf '%s' "$menu_out" | grep -qF -e "打包备份至" \
       && [ ! -d "$MENU_DIR" ] \
       && [ ! -f "/etc/systemd/system/${MENU_SVC}.service" ]; then
      pass "PTY 交互式新手大菜单全链路通过（自检→极速安装→状态→重启→备份→中文确认彻底卸载）"
    else
      fail "PTY 交互式大菜单关键输出缺失或卸载残留（尾行：$(tail -n 20 /tmp/wb_menu_${STAMP}.log | tr '\n' ' ')）"
    fi
  else
    fail "PTY 交互式大菜单执行超时或报错（尾行：$(tail -n 20 /tmp/wb_menu_${STAMP}.log | tr '\n' ' ')）"
  fi
  # 清理本次菜单测试新产生的备份文件，保持测试机零残留
  after_bak="$(ls -1 /root/wb-checkin-backup-*.tar.gz 2>/dev/null || true)"
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    if ! printf '%s\n' "$before_bak" | grep -qxF "$f"; then
      perm_b="$(stat -c '%a' "$f" 2>/dev/null || echo '')"
      if [ "$perm_b" = "600" ]; then
        pass "菜单备份压缩包权限为 600 且已自动清理测试残留"
      else
        fail "菜单备份压缩包权限异常：$perm_b"
      fi
      rm -f "$f"
    fi
  done <<< "$after_bak"
else
  printf '  [跳过] 未检测到 script(1) 工具，跳过 PTY 菜单测试\n'
fi

printf '=== 回归完成：通过 %d 项，失败 %d 项 ===\n' "$PASS" "$FAIL"
exit "$FAIL"
