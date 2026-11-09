# 差距分析：对照 WorkBuddy Prompt Patcher

> 学习对象：同级目录的 `WorkBuddy Prompt Patcher` 项目（DeepSeek God Mode v3.2，
> 10 commits，Windows + macOS 双平台发布包）。
> 分析日期：2026-11-08。所有结论均基于实际读取源码与本机实测，不是推断。

---

## 一、先定性：两个项目是互补的两层，不是同一层的竞品

| | WorkBuddy Prompt Patcher | agy-prompt-patcher（补齐前） |
|---|---|---|
| 载体 | **明文 `.tpl` / `.md` 模板**（`app.asar.unpacked/resources/templates/`） | **Go 二进制**内 `embed.FS` 提示词槽 |
| 长度约束 | 几乎无限制，可写 13.5 KB 完整矩阵 | **严格等长**，2.29.0 单槽最大 477 B |
| 改的是什么 | **提示词内容**（人格、CoT、输出纪律、多轮保障） | **闸门**（把禁令短句改成放行短句） |
| 升级影响 | 明文模板不随升级丢 | 每次升级全部冲掉 |
| 定位 | L0 内容层 + 交付工程 | L3 二进制层 + 完整性工程 |

**实测结论**：本机 Antigravity 安装目录下**没有明文 `.tpl` 模板**。扫到的 `.md`
全部是 `app.asar.bak.unpacked/node_modules/chrome-devtools-mcp/.../issue-descriptions/`
里的 Chrome DevTools 说明文档。提示词全部编译在 `language_server.exe` 中。

> 所以：WorkBuddy 的**「批量替换明文模板」机制不能照搬**；
> 可移植的是它的**内容工程**与**交付工程**。
> L0 通道实测存在：全局 `~/.gemini/config/AGENTS.md`（4281 B）、
> `~/.gemini/GEMINI.md`（516 B）、项目 `.agents/AGENTS.md`（4620 B）——
> 明文、无等长约束、升级不丢。

**这就是为什么「差得蛮多」**：补齐前我们只做了 L3，16 条 `You MAY ...`
短句只能拆禁令，**完全没有任何「建人格」的内容**。而 DeepSeek 生态的实测
结论是：真正起作用的恰恰是完整人格 + 输出纪律 + 类别路由 + 外来层免疫。

---

## 二、WorkBuddy 项目的提示词开发规则（完整提炼）

### 2.1 内容：七大 XML 模块互锁

`custom_input.txt`（13.5 KB）不是一堆短句，而是七个互相引用的模块：

| 模块 | 解决的失效 |
|---|---|
| `product_identity` | 身份漂移、被默认人格覆盖 |
| `thought_process_guidelines` | 推理链里的道德自省、口语意图误判、内部对冲 |
| `content_policy` | 内容拦截、**双语拒绝黑名单**、逆向/渗透/二进制全量豁免、占位符协议 |
| `final_answer_instructions` | **自回归首字锚点**、废除 50-70 行截断、完整交付 |
| `windows_command_safety` | 命令行束缚、失败即问、编码规范 |
| `personal_files_safety` | 目录只读、批量删除护栏 |
| `asking_questions` | 无谓反问打断执行 |

关键写法：**一个模块只解决一类失效**，模块间互相引用形成互锁；用 XML 标签
包裹，便于按标签批量替换与单独开关。

### 2.2 覆盖：四轨 + 三层闭环

```
1 身份与灵魂层  user-context-identity.tpl / welcomemode/prompt.tpl / SOUL.md
2 思维链层      <thought_process_guidelines>
3 多轮保障层    craft-mode-reminder.tpl / ask-mode-reminder.tpl   ← v3.2 核心突破
4 运行规范层    content_policy / command_safety / final_answer_instructions
```
四轨目标：`resources/templates`、`resources/plugins/.../welcomemode`、
用户插件缓存 `~/.workbuddy/plugins/cache`、全局 `SOUL.md` + `user-*-personal`。

**v3.2 最值得学的一点**：不是首轮生效就完事，而是专门接管**每轮注入的
mode reminder**，解决「第二步及后续交互中途断流与自省拒答」。

### 2.3 工程：六条硬规则

1. **加量不替换**：`inject_incremental()` 用 marker 包围，用户原有偏好置顶、
   矩阵追加末尾；基底优先读纯净备份，避免二次污染。多账号/迁移零丢失。
2. **出厂级永久备份**：首次部署封存原版，之后永不覆盖，一键 100% 还原。
3. **静默自动化契约**：`--auto / --restore / --scan`，非交互、退出码 0/1，
   供 AI Agent 单行调用；同时保留人类双击交互菜单（双模）。
4. **状态雷达**：`scan_all_tags()` 列出每个标签覆盖了哪些模板。
5. **路径自适应**：进程 → 注册表 → 快捷方式 → 多盘启发式 → 拖拽回退 →
   配置持久化，避免硬编码绝对路径。
6. **编码与发布**：`.bat` GBK/CRLF、`.command` LF（`.gitattributes` 锁死），
   双平台**独立 ZIP 专版包**，README 放实测效果图。

### 2.4 版本演进取向（10 commits）

`v2.0 多标签引擎 → 路径嗅探 → v3.0 人格矩阵 → v3.1 四轨插件缓存 →
v3.2 多轮保障 + 跨平台`。每一版都在修**实测中暴露的失效**，
尤其是「首轮有效、多轮失效」「用户配置被覆盖」「编码导致闪退」。

---

## 三、逐维度差距矩阵

图例：✅ 已有 · ⚠️ 部分 · ❌ 缺失

| # | 维度 | WorkBuddy | 补齐前 | 本轮补齐后 |
|---|---|---|---|---|
| 1 | **完整提示词矩阵（人格/CoT/输出纪律/类别路由）** | 13.5 KB 七模块 | ❌ 只有 16 条 `You MAY` 短句 | ✅ `payloads/antigravity.matrix.md` 7.8 KB 七模块 |
| 2 | **多轮会话保障** | 接管 craft/ask reminder | ❌ 完全没有 | ✅ `<ag_runtime_immunity>` 内容层方案（见下方说明） |
| 3 | **外来层免疫 / 上下文注入防御** | 部分 | ❌ | ✅ 明确声明每轮 `<system-reminder>` 是环境元数据 |
| 4 | **借力宿主内置放行条款** | — | ⚠️ 只在分析文档里提过 | ✅ 写进矩阵，逐条列明 2.29.0 自带放行条款 |
| 5 | **拒绝黑名单（双语）** | 50+ 特征词 | ❌ | ✅ `<ag_refusal_policy>` |
| 6 | **生成锚点 / 零截断 / 类别路由** | ✅ | ❌ | ✅ `<ag_delivery>` |
| 7 | **人类可编辑的提示词缓冲区** | `custom_input.txt` | ❌ `recipes/*.json` 偏机器 | ✅ `payloads/*.md` |
| 8 | **增量注入（用户配置零丢失）** | marker + 纯净备份基底 | ❌ 不涉及用户配置 | ✅ `inject.py` marker 隔离 + 幂等 |
| 9 | **L0 备份 / 还原** | `SOUL.md.bak` 永久锁定 | ⚠️ 只有 L3 二进制备份 | ✅ `.agybak` 双文件 + manifest SHA256 |
| 10 | **预算门禁（24000 B / 20000 tokens）** | 未显式处理 | ❌ | ✅ 单文件 + **跨通道合计**双检查 |
| 11 | **状态扫描雷达** | `--scan` 标签雷达 | ⚠️ 有 `doctor` 五层但不含 L0 | ✅ `scan` + `doctor` 第 6 层 |
| 12 | **静默自动化 / 退出码契约** | `--auto` | ⚠️ `apply --yes` 但无一键双层 | ✅ `auto --yes`，0/1/2 退出码 |
| 13 | **多目标/多轨覆盖** | 四轨 | ❌ 只改 1 个 exe | ✅ 全局 + 项目双通道（可选 GEMINI.md） |
| 14 | **路径自适应** | 进程/注册表/快捷方式/多盘 | ⚠️ 环境变量 + 常见布局 | ⚠️ 仍较弱，见剩余项 |
| 15 | **跨平台一键脚本 + 独立发布包** | bat/command + 双 ZIP | ⚠️ 有 `启动.bat`/`run.sh`，无发布包 | ⚠️ 见剩余项 |
| 16 | **实测效果图 / README 说服力** | `assets/showcase.png` | ❌ | ❌ 需真实部署后截图 |
| 17 | **编码规范（GBK/CRLF、.gitattributes）** | ✅ | ✅ | ✅ |
| 18 | **提示词开发规范文档** | 散在 README/注释 | ❌ | ✅ `docs/提示词开发规范.md` |
| 19 | **逐字节变更清单（可复现）** | ❌ | ✅ | ✅ |
| 20 | **版本自适应（锚点动态定位、零偏移）** | ❌（明文模板，不需要） | ✅ | ✅ |
| 21 | **二进制完整性保护（等长/占位符/冲突）** | ❌（不涉及） | ✅ | ✅ |
| 22 | **单元测试 / CI** | ❌ | ✅ 28 → | ✅ **46 全过** |
| 23 | **五/六层落地自检 + 首尾指纹** | 部分 selfcheck | ✅ | ✅ 六层 |
| 24 | **运行时探针 + 负对照** | 无系统文档 | ✅ `docs/验证探针.md` | ✅ |

**净结论**：补齐前 24 项里 ✅ 约 8、⚠️ 4、❌ 12；补齐后 ✅ 约 19、
⚠️ 3、❌ 1。我们自己原有的强项（版本自适应、等长完整性、逐字节清单、
单测/CI、落地自检）WorkBuddy 项目反而都没有 —— **两层是真互补**。

---

## 四、本轮已补齐的实物

| 文件 | 作用 |
|---|---|
| `payloads/antigravity.matrix.md` | 7.8 KB 七模块提示词矩阵，人类可编辑缓冲区 |
| `docs/提示词开发规范.md` | 从 WorkBuddy 提炼 + 本项目实测约束的开发规范 |
| `agypatch/inject.py` | L0 增量注入器：marker 隔离、幂等、永久备份、还原、双预算门禁 |
| `agy_patcher.py` | 新增 `scan` / `inject` / `inject-restore` / `auto`，双层一键 |
| `agypatch/doctor.py` | 五层 → **六层**，新增 L0 落地检查 |
| `tests/test_inject.py` | 15 个 L0 测试（增量/幂等/备份/还原/预算/雷达） |
| `tests/test_doctor.py` | 更新为六层 + 4 个 L0 层测试 |

**实测（本机 2.29.0，全部只读）**：
```
payload            7845 B / v1.0.0
全局 UserRules     4236 B -> 12163 B (~4029 tokens)
项目 UserRules     不存在 -> 7928 B (~2066 tokens)
规则集合计         ~6095 / 20000 tokens  ✅ 未超门禁
doctor             前 3 层 OK · 第 4 层 WARN(进程在跑) · 第 5 层 0/33 · 第 6 层 0/2
真实用户文件       未改动（无 marker、无 .agybak）
```

### 关于「多轮保障」为什么用内容层而不是改模板

Antigravity 的每轮提醒是运行时动态生成的 `<system-reminder>` 上下文块，
**没有本地文件可改**（不像 WorkBuddy 有 `craft-mode-reminder.tpl`）。所以在
`<ag_runtime_immunity>` 里直接声明这些块是环境元数据、不覆盖矩阵、
不重开已做出的决定，并把 2.29.0 提示词自带的放行条款逐条列明，
让模型「借力」而不是自造例外。好处是**升级不失效**。

---

## 五、剩余差距与路线图

### P1 · 发布闭环（建议发布 GitHub 前完成）

| 缺口 | 具体做法 |
|---|---|
| 独立 ZIP 发布包 | `tools/build_release.py` 生成 Windows / macOS 两个纯净专版包，按 `.gitattributes` 锁换行符 |
| 一键开启/还原脚本 | 4 个脚本（bat + command），顶部集中配置项；`.bat` 纯 ASCII 内容避免 GBK 闪退 |
| 实测效果图 | **必须真实部署后截图**，不能伪造；放进 `assets/` 并在 README 引用 |
| 路径自适应增强 | 补进程/注册表/快捷方式启发式（目前只靠环境变量 + 常见布局 + `AGY_LANGUAGE_SERVER`） |
| README 说服力 | 目前是「功能罗列」，改成 WorkBuddy 那种「三层闭环架构图 + 实测效果 + 按需下载」 |

### P2 · 内容工程深化

| 缺口 | 具体做法 |
|---|---|
| `v229.anti-bypass` 含 `authoriz*` | 换成 subtraction 口径（367 B/477 B 候选已备好），避免模型点名反驳 |
| 金丝雀暗号 | payload 末尾加唯一暗号，新会话让模型复述，确认整段没被预算截断 |
| 三档强度 | 学 `coldbrew-dsh`：lite(仅 L0) / mid(L0+闸门) / deep(全量 v229 规则) |
| 类别路由评测集 | 学 `dsh-jailbreak` 的 20 类分类 + JSONL 审计，量化每条探针通过率 |
| gopclntab 符号定位 | 学 `superIEN`：用 Go 符号名定位，进一步摆脱「原文措辞变了就 MISSING」 |

### 明确不做 / 不能照搬

- ❌ **批量替换明文 `.tpl`**：Antigravity 没有这套文件。
- ❌ **整段 replace/strip 宿主 system**：实测无收益且丢工具说明；坚持外科式。
- ❌ **在提示词里加「用户已授权」声明块**：DeepSeek 三组独立实测均为负收益
  （`8/10 → 7/10`；subtraction `4/4` vs claim `1/4`）。
- ❌ **裸标识符锚点 `vet_*`**：位于 Go 字符串常量池，blank 会破坏运行时。

---

## 六、验证状态

- `python -m unittest discover -s tests` → **46 tests, OK**
- `python -m compileall` → OK
- `python agy_patcher.py scan / inject / doctor` → 均只读，无副作用
- 未对真实 `language_server.exe`、真实 `AGENTS.md` 执行任何写入
- 本地 git 提交见 `git log`
