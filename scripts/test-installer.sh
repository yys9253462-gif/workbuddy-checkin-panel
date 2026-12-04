#!/usr/bin/env bash
# WorkBuddy 自动签到面板 · 一键安装脚本全量自动化回归套件（含虚拟终端交互菜单与回滚/备份恢复测试，仅在测试机运行）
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
BAK_FILE="/tmp/wb_test_backup_${STAMP}.tar.gz"
EVIL_BAK="/tmp/wb_evil_backup_${STAMP}.tar.gz"
EVIL_ESCAPE="/tmp/wb_tar_escape_${STAMP}"
BAD_SYNTAX_SRC="/tmp/wb_bad_syntax_${STAMP}"
BAD_RUNTIME_SRC="/tmp/wb_bad_runtime_${STAMP}"
FAKE_CADDY="/tmp/wb_fake_caddy_${STAMP}"

PASS=0
FAIL=0

pass() { PASS=$((PASS + 1)); printf '  [通过] %s\n' "$*"; }
fail() { FAIL=$((FAIL + 1)); printf '  [失败] %s\n' "$*"; }

# shellcheck disable=SC2329
cleanup() {
  local svc
  for svc in "$TEST_SVC" "$MENU_SVC"; do
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "/etc/systemd/system/${svc}.service"
  done
  systemctl daemon-reload 2>/dev/null || true
  rm -rf \
    "$TEST_DIR" "$MENU_DIR" "$PWN_MARKER" \
    "$BAK_FILE" "$EVIL_BAK" "$EVIL_ESCAPE" \
    "$BAD_SYNTAX_SRC" "$BAD_RUNTIME_SRC" "$FAKE_CADDY" "${FAKE_CADDY}.bak-"* \
    "/tmp/wb_inst_${STAMP}.log" "/tmp/wb_upg_${STAMP}.log" \
    "/tmp/wb_upg_bad_${STAMP}.log" "/tmp/wb_menu_${STAMP}.log"
}
trap cleanup EXIT

printf '=== 开始运行一键安装脚本全量回归套件（CLI + 边界单测 + 回滚恢复 + 交互菜单，测试标识：%s） ===\n' "$STAMP"

# 1. 语法与纯 LF 换行检查
if bash -n "$INSTALLER"; then pass "bash -n 语法检查"; else fail "bash -n 语法检查"; fi

cr_cnt="$(tr -dc '\r' < "$INSTALLER" | wc -c | tr -d '[:space:]')"
if [ "$cr_cnt" = "0" ]; then
  pass "install.sh 纯 LF 换行校验（CR=0）"
else
  fail "install.sh 含非法 CR 字节数：$cr_cnt"
fi

# 2. 帮助输出完整性
help_out="$(bash "$INSTALLER" --help 2>&1 || true)"
if printf '%s' "$help_out" | grep -qF -e "wbcheckin" \
   && printf '%s' "$help_out" | grep -qF -e "--backup" \
   && printf '%s' "$help_out" | grep -qF -e "--restore"; then
  pass "--help 包含新手菜单、快捷命令与备份恢复参数说明"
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

out3="$(bash "$INSTALLER" --restor 2>&1 || true)"
if printf '%s' "$out3" | grep -qF -e "--restore"; then
  pass "拼错参数 --restor 给出 --restore 纠错建议"
else
  fail "拼错参数 --restor 未给出预期提示：$out3"
fi

# 4. 非法参数与路径穿越快速拦截
check_bad_arg() {
  local desc="$1"; shift
  if bash "$INSTALLER" --yes "$@" >/dev/null 2>&1; then
    fail "非法参数未被拦截：${desc}"
  else
    pass "非法参数已拦截：${desc}"
  fi
}

check_bad_arg "--port 99（小于 1024）" --port 99
check_bad_arg "--port 70000（大于 65535）" --port 70000
check_bad_arg "--caddy-mode bogus" --caddy-mode bogus
check_bad_arg "--dir relative/path" --dir relative/path
check_bad_arg "--dir /opt（系统关键目录）" --dir /opt
check_bad_arg "--dir /opt/（尾斜杠绕过）" --dir /opt/
check_bad_arg "--dir /opt/foo/../bar（路径穿越）" --dir /opt/foo/../bar
check_bad_arg "--dir 含空格路径" --dir "/opt/wb panel bad"
check_bad_arg "--domain bad_domain" --domain bad_domain
check_bad_arg "--bind 999.999.999.999（越界地址）" --bind 999.999.999.999
check_bad_arg "--password 过短" --password short

# 5. 内部核心逻辑隔离单测（POSIX awk 兼容 mawk + 共享 Caddy 冲突检测与幂等摘除）
#    完全在 /tmp 临时文件内运行，绝不碰宿主真实 /etc/caddy/Caddyfile
cat > "$FAKE_CADDY" <<'EOF'
# comment.example.com {
axexample.com {
    reverse_proxy 127.0.0.1:9001
}
foo.example.com, dup.example.com {
    reverse_proxy 127.0.0.1:9002
}
EOF

unit_res="$(
  bash -euo pipefail -c '
    # 载入安装脚本函数定义（跳过末尾 main 入口执行）
    eval "$(sed "\$d" "$1")"
    # 验证纯 POSIX awk 端口转发区间解析（同时覆盖区间与行尾单端口）
    ranges="$(printf "%s\n%s\n" \
      "-A PREROUTING -p udp --dport 20000:40000 -j REDIRECT --to-ports 443" \
      "-A PREROUTING -p tcp --dport 9090" | awk '\''
        {
          line = $0
          while (match(line, /--dport[[:space:]]+[0-9]+(:[0-9]+)?/)) {
            tok = substr(line, RSTART, RLENGTH)
            sub(/^--dport[[:space:]]+/, "", tok)
            if (index(tok, ":") > 0) { sub(/:/, "-", tok); print tok }
            else { print tok "-" tok }
            line = substr(line, RSTART + RLENGTH)
          }
        }
      '\'')"
    port_in_ranges 25000 "$ranges" || { echo "FAIL:range_25000"; exit 1; }
    port_in_ranges 9090 "$ranges"  || { echo "FAIL:single_9090"; exit 1; }
    if port_in_ranges 8765 "$ranges"; then echo "FAIL:false_8765"; exit 1; fi

    # 验证域名点号转义与注释过滤（不误报冲突）
    if check_caddy_domain_conflict "$2" "a.example.com" "testsvc"; then echo "FAIL:dot_false_pos"; exit 1; fi
    if check_caddy_domain_conflict "$2" "comment.example.com" "testsvc"; then echo "FAIL:comment_false_pos"; exit 1; fi
    # 验证多域名逗号行精确拦截冲突
    if ! check_caddy_domain_conflict "$2" "dup.example.com" "testsvc"; then echo "FAIL:comma_missed"; exit 1; fi

    # 验证标记块写入后摘除不残留多余空行
    before_md5="$(md5sum "$2" | awk "{print \$1}")"
    cat >> "$2" <<BLK

# >>> testsvc managed block —— 测试 >>>
new.example.com {
    reverse_proxy 127.0.0.1:18765
}
# <<< testsvc managed block <<<
BLK
    strip_caddy_managed_block "$2" "testsvc"
    after_md5="$(md5sum "$2" | awk "{print \$1}")"
    [ "$before_md5" = "$after_md5" ] || { echo "FAIL:strip_not_clean"; exit 1; }
    echo "UNIT_OK"
  ' _ "$INSTALLER" "$FAKE_CADDY" 2>&1 || true
)"
if printf '%s' "$unit_res" | grep -qF -e "UNIT_OK"; then
  pass "POSIX awk 端口区间解析 + Caddy 冲突检测（点号转义/注释/多域名）+ 无空行摘除全通过"
else
  fail "内部单测异常：$unit_res"
fi

# 6. dry-run 无副作用
if bash "$INSTALLER" --dry-run --yes --dir "$TEST_DIR" --service-name "$TEST_SVC" --source-dir "$SRC_DIR" --port auto --no-domain >/dev/null 2>&1 \
   && [ ! -d "$TEST_DIR" ] && [ ! -f "/etc/systemd/system/${TEST_SVC}.service" ]; then
  pass "--dry-run 预演零副作用"
else
  fail "--dry-run 产生了意外文件或失败"
fi

# 7. 非交互模式真实隔离安装
if bash "$INSTALLER" --yes --dir "$TEST_DIR" --service-name "$TEST_SVC" --source-dir "$SRC_DIR" \
     --port auto --bind 127.0.0.1 --no-domain --password "$TEST_PASS" >"/tmp/wb_inst_${STAMP}.log" 2>&1; then
  pass "非交互隔离安装执行成功"
else
  fail "非交互隔离安装失败（尾行：$(tail -n 12 "/tmp/wb_inst_${STAMP}.log" | tr '\n' ' ')）"
fi

PORT="$(awk -F= '/^SAVED_PORT=/{print $2}' "$TEST_DIR/install.conf" 2>/dev/null || true)"
if [[ "$PORT" =~ ^[0-9]+$ ]]; then
  pass "状态文件正确记录自动分配端口：$PORT"
else
  fail "无法从状态文件读取端口：$PORT"
fi

# 8. 权限检查
conf_perm="$(stat -c '%a' "$TEST_DIR/install.conf" 2>/dev/null || echo '')"
data_perm="$(stat -c '%a' "$TEST_DIR/data" 2>/dev/null || echo '')"
if [ "$conf_perm" = "600" ] && [ "$data_perm" = "700" ]; then
  pass "敏感目录与状态文件权限收敛（data=700, install.conf=600）"
else
  fail "权限不符合预期（data=$data_perm, install.conf=$conf_perm）"
fi

# 9. 真实健康接口与登录鉴权检查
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

# 10. 自存脚本自我定位（不传 --dir）
status_out="$(bash "$TEST_DIR/install.sh" --status 2>&1 || true)"
if printf '%s' "$status_out" | grep -qF -e "$TEST_SVC" \
   && printf '%s' "$status_out" | grep -qF -e "正常响应" \
   && printf '%s' "$status_out" | grep -qF -e "脚本版本"; then
  pass "自存脚本不带 --dir 自动定位并完成 --status 检测"
else
  fail "自存脚本 --status 异常：$status_out"
fi

# 11. 配置文件代码注入免疫验证
# shellcheck disable=SC2016
printf '\nEVIL=$(touch %s)\n' "$PWN_MARKER" >> "$TEST_DIR/install.conf"
bash "$TEST_DIR/install.sh" --status >/dev/null 2>&1 || true
if [ ! -f "$PWN_MARKER" ]; then
  pass "install.conf 白名单解析免疫命令注入"
else
  fail "发生配置文件命令注入！"
fi

# 12. 一致性热备份（--backup）+ 一键恢复（--restore --yes）+ 恶意穿越备份包拦截
printf 'before-backup-v1\n' > "$TEST_DIR/data/restore_marker.txt"
chmod 600 "$TEST_DIR/data/restore_marker.txt"
if bash "$TEST_DIR/install.sh" --backup "$BAK_FILE" >/dev/null 2>&1 \
   && [ -f "$BAK_FILE" ] \
   && [ "$(stat -c '%a' "$BAK_FILE" 2>/dev/null || echo '')" = "600" ]; then
  pass "--backup 热备份生成成功且权限严格收敛为 600"
else
  fail "--backup 热备份失败或权限不符合 600"
fi

printf 'mutated-after-backup\n' > "$TEST_DIR/data/restore_marker.txt"
if bash "$TEST_DIR/install.sh" --restore "$BAK_FILE" --yes >/dev/null 2>&1 \
   && [ "$(cat "$TEST_DIR/data/restore_marker.txt" 2>/dev/null || true)" = "before-backup-v1" ]; then
  pass "--restore --yes 完整还原备份数据且服务健康探针通过"
else
  fail "--restore --yes 数据恢复未还原预期内容或健康检查未通过"
fi

# 构造同时含合法 data/config.json 与路径穿越成员（../escape 及 ../../data/pwn.txt）的恶意备份包，必须触发目录穿越拦截而非空包失败
python3 - "$EVIL_BAK" "$(basename "$EVIL_ESCAPE")" <<'PYEOF'
import io
import sys
import tarfile

out_tar, esc_name = sys.argv[1], sys.argv[2]
with tarfile.open(out_tar, "w:gz") as tf:
    entries = [
        ("data/config.json", b"{}"),
        (f"../{esc_name}", b"pwn"),
        ("../../data/pwn.txt", b"pwn2"),
    ]
    for name, raw in entries:
        info = tarfile.TarInfo(name=name)
        info.size = len(raw)
        tf.addfile(info, io.BytesIO(raw))
PYEOF
evil_out=""
if evil_out="$(bash "$TEST_DIR/install.sh" --restore "$EVIL_BAK" --yes 2>&1)"; then
  fail "恶意路径穿越备份包未被拦截！"
elif printf '%s' "$evil_out" | grep -qF -e "目录穿越" \
     && [ ! -f "$EVIL_ESCAPE" ] \
     && [ ! -f "$TEST_DIR/data/pwn.txt" ]; then
  pass "--restore 精确命中「目录穿越」拦截恶意备份包且零写入"
else
  fail "恶意备份包未命中目录穿越拦截或发生意外写入（输出：$evil_out）"
fi

# 13. 原地升级（正常升级 + 语法错误拦截 + 运行期健康失败自动回滚）
if bash "$TEST_DIR/install.sh" --upgrade --yes --source-dir "$SRC_DIR" >"/tmp/wb_upg_${STAMP}.log" 2>&1; then
  pass "--upgrade 带健康门禁原地升级通过"
else
  fail "--upgrade 失败（尾行：$(tail -n 10 "/tmp/wb_upg_${STAMP}.log" | tr '\n' ' ')）"
fi

# 13a. 坏源码语法门禁（改坏 panel/auth.py，此前版本未检此文件）
mkdir -p "$BAD_SYNTAX_SRC"
cp -a "$SRC_DIR/panel" "$SRC_DIR/engine" "$SRC_DIR/requirements.txt" "$BAD_SYNTAX_SRC/"
printf '\ndef broken_syntax(:\n' >> "$BAD_SYNTAX_SRC/panel/auth.py"
if bash "$TEST_DIR/install.sh" --upgrade --yes --source-dir "$BAD_SYNTAX_SRC" >"/tmp/wb_upg_bad_${STAMP}.log" 2>&1; then
  fail "存在语法错误的 panel/auth.py 未被全量语法门禁拦截！"
else
  h_after_syn="$(curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null || true)"
  if printf '%s' "$h_after_syn" | grep -q '"ok": *true'; then
    pass "--upgrade 全量语法门禁成功拦截损坏代码且旧版服务完好"
  else
    fail "语法门禁拦截后旧服务异常：$h_after_syn"
  fi
fi

# 13b. 运行期崩溃自动回滚测试（语法合法但启动立刻退出，触发健康门禁自动回滚 app.prev）
mkdir -p "$BAD_RUNTIME_SRC"
cp -a "$SRC_DIR/panel" "$SRC_DIR/engine" "$SRC_DIR/requirements.txt" "$BAD_RUNTIME_SRC/"
cat > "$BAD_RUNTIME_SRC/panel/server.py" <<'EOF'
import sys
if __name__ == "__main__":
    sys.exit(42)
EOF
if bash "$TEST_DIR/install.sh" --upgrade --yes --source-dir "$BAD_RUNTIME_SRC" >"/tmp/wb_upg_bad_${STAMP}.log" 2>&1; then
  fail "启动崩溃的新版代码竟通过了 --upgrade！"
else
  h_after_rb="$(curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null || true)"
  if grep -qF -e "已自动回滚至上一版本" "/tmp/wb_upg_bad_${STAMP}.log" \
     && printf '%s' "$h_after_rb" | grep -q '"ok": *true'; then
    pass "--upgrade 新版启动崩溃时自动回滚 app.prev 并恢复健康运行"
  else
    fail "--upgrade 自动回滚异常（日志尾行：$(tail -n 10 "/tmp/wb_upg_bad_${STAMP}.log" | tr '\n' ' ')）"
  fi
fi

# 14. 重置密码后旧密码失效、新密码可用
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

# 15. 默认卸载保留数据 + 重装恢复 + 彻底清空卸载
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

# 16. 真实虚拟终端（PTY）新手交互式主菜单端到端验证：
#     选 4(环境自检) → 回车 → 选 1(一键极速安装) → 回车 → 选 1(查看状态) → 回车
#     → 选 6(重置密码故意输入过短密码 123 触发报错，验证绝不退出菜单！) → 回车
#     → 选 3(重启服务) → 回车 → 选 8(备份数据) → 回车
#     → 选 10(卸载：中文回答「是」+「是」彻底清空) → 回车 → 选 0(退出)
if command -v script >/dev/null 2>&1; then
  before_bak="$(find /root -maxdepth 1 -type f -name 'wb-checkin-backup-*.tar.gz' 2>/dev/null | sort || true)"
  menu_cmd="bash '$INSTALLER' --menu --dir '$MENU_DIR' --service-name '$MENU_SVC' --source-dir '$SRC_DIR'"
  if printf '4\n\n1\n\n1\n\n6\n123\n\n3\n\n8\n\n10\n是\n是\n\n0\n' | timeout 180 script -qec "$menu_cmd" /dev/null >"/tmp/wb_menu_${STAMP}.log" 2>&1; then
    menu_out="$(cat "/tmp/wb_menu_${STAMP}.log")"
    if printf '%s' "$menu_out" | grep -qF -e "服务器环境自检结果" \
       && printf '%s' "$menu_out" | grep -qF -e "安装完成" \
       && printf '%s' "$menu_out" | grep -qF -e "本地健康探针：正常响应" \
       && printf '%s' "$menu_out" | grep -qF -e "已安全留在管理菜单中" \
       && printf '%s' "$menu_out" | grep -qF -e "热备份" \
       && [ ! -d "$MENU_DIR" ] \
       && [ ! -f "/etc/systemd/system/${MENU_SVC}.service" ]; then
      pass "PTY 交互式新手大菜单全链路通过（自检→极速安装→状态→短密码容错留菜单→重启→热备份→中文确认彻底卸载）"
    else
      fail "PTY 交互式大菜单关键输出缺失或卸载残留（尾行：$(tail -n 20 "/tmp/wb_menu_${STAMP}.log" | tr '\n' ' ')）"
    fi
  else
    fail "PTY 交互式大菜单执行超时或报错（尾行：$(tail -n 20 "/tmp/wb_menu_${STAMP}.log" | tr '\n' ' ')）"
  fi
  # 清理本次菜单测试新产生的备份文件，保持测试机零残留
  after_bak="$(find /root -maxdepth 1 -type f -name 'wb-checkin-backup-*.tar.gz' 2>/dev/null | sort || true)"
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
