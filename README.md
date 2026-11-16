# Learning Practice · 学习练习

把飞书题库变成每天可以继续的练习：保存作答与备注，按表现安排复习，再用面试和复盘检查薄弱点。

这是一个本机个人学习工具，采用 Python 3.12、FastAPI、Jinja2、原生 JavaScript 和 SQLite。Windows 提供双击启动入口和独立的每日评分提醒。

## 能做什么

| 环节 | 功能 |
| --- | --- |
| 题库 | 手动对齐飞书 Docx／Wiki 来源，保留题目版本、图片和表格资料；模糊边界待确认。 |
| 练习 | 每日题单与自由练习分开，代码／八股独立选择；确认后的未完成题跨天继续。 |
| 复习 | 新题与到期复习题比例可调，使用固定版本的 FSRS 安排巩固与低频维护。 |
| 面试与复盘 | 按方向面试、围绕已有练习追问，个人复盘与模型复盘分别保存。 |
| 记录 | 保存回答、备注、自评和评价；提供完整备份与隔离恢复工具。 |
| 每日评分 | 运动、学习、生活各 0–10 分；Windows 原生提醒，修改保留历史。 |

## 界面

![复习库桌面界面，使用合成题目展示](docs/images/review-desktop.png)

截图使用隔离合成数据，不包含个人学习记录。完整操作说明见 [离线使用手册](README.html)。

## 安装

先准备 Python 3.12 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)，下载或克隆本仓库后进入项目根目录：

```powershell
uv sync --locked --dev
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

在本机 `.env` 配置 `AGNES_API_KEY`。读取飞书需要另行安装、登录 `lark-cli`，并使用有题源读取权限的身份。首次进入“题库与来源”登记自己的来源；仓库不附带真实题库或密钥。

Windows 日常使用：双击项目内的 **打开学习练习.cmd**，浏览器打开 [本机学习页面](http://127.0.0.1:8000/)。开发时也可在项目根目录运行：

```powershell
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

已安装虚拟环境、但当前命令行没有 uv 时，可使用 `.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`。安装与迁移细节见 [安装说明](PORTABLE_SETUP.html)。

## 使用

1. 在“题库与来源”登记并手动对齐题源，处理待确认或缺失的资料。
2. 在“今天”设置代码／八股数量与旧题比例（0–100%），确认题单后开始；自由练习可独立抽原题，或主动生成变种题。
3. 代码题保存备注和会做／不会做自评，八股保存回答与备注。保存后继续下一题，参考答案和历史按需展开。
4. 在复习库接着巩固，在面试中练习表达，在独立复盘页回顾当天记录。

未完成题跨天保留；新增题单不会取消旧题。放弃只取消待练安排，不计练习或不会，草稿和历史保留。模型评价失败不会丢失已保存回答；结果未确认时，先恢复原提交，后来补写的草稿继续保留。

第一次实际保存练习或面试回答会安排巩固，不补算独立通过。巩固按连续 3 个不同日期独立通过、最后实际学习间隔至少 7 天、下次间隔至少 30 天进入低频维护；再次不会返回巩固。这是应用的初始标准，不代表永久掌握。查看参考或含答案的历史后 24 小时内不增加独立通过。

关闭网页即可结束浏览，后台仍可运行；关机或注销后，需要再次双击入口。每日评分提醒是独立的 Windows 任务，首次默认 23:00，可在“每日评分”调整；已有偏好继续保留。

## 代码结构

```text
app/
  adapters/   外部进程和 HTTP 边界
  core/       插件装配、模型任务、幂等与备份
  learning/   常驻学习事实、练习与复习保护
  plugins/    七个可选业务模块及各自页面、资源
  routes/     常驻 HTTP 路由与共享依赖声明
  parsers/    飞书内容解析与边界识别
  storage/    SQLite、迁移和事务
  static/     公共样式与浏览器脚本
scripts/      本地启动、恢复和验证工具
tests/        隔离回归、公共 fixture 与 Node 逻辑检查
docs/         当前说明、合成截图与历史归档
```

可选模块：sources、today、free_practice、review、knowledge_interview、assessment、reflection。共享学习事实、练习、设置／备份和每日评分常驻。开发规则见 [AGENTS.md](AGENTS.md)。

## 验证

开发验证另需 Node.js 24；安装锁定的开发依赖后运行：

```powershell
uv run --locked python scripts/check.py
```

入口依次执行 Ruff、全部 Python 测试和自动发现的 `tests/browser_*.cjs`，任一步失败立即停止。选择部分 Python 用例可使用 `uv run --locked python scripts/check.py -- tests/test_main.py -x`，Ruff 和全部 Node 检查仍会运行。已有环境可直接执行 `python scripts/check.py`。

Windows CI 调用相同入口，包含启动器测试。自动化回归使用临时数据库与外部服务替身，不需要真实飞书或模型凭据；Node 脚本是逻辑回归，实际浏览器验收另行记录。实际通过结果和未验证项见 [实施状态](IMPLEMENTATION_STATUS.md)。

## 数据与限制

- 默认数据在 `data/`；`LEARNING_DATA_DIR` 可指定目录。时区默认 `Asia/Shanghai`，可由 `LEARNING_TIMEZONE` 指定；相对配置路径从项目根目录解析。配置示例见 [.env.example](.env.example)。
- `.env`、`local-config.*`、数据库、媒体归档和备份是本机资料，不进入公开仓库。迁移电脑需单独搬运数据、重建虚拟环境和配置访问权限。
- 支持本机单人、单进程运行；不要配置多个 Uvicorn worker。模型恢复可能重复发出外部调用，但学习结果只由当前执行者采用一次。
- 模型结果仍可能错误，生成题的模型核对不保证事实正确；图片依赖的回答不能自动可靠评分。复杂候选的完整多题拆分编辑器尚未实现。
- 浏览器草稿不计已提交学习，也不在服务端 ZIP 备份中；草稿不跨设备共享，禁止浏览器存储时不保证刷新恢复。

## 文档与历史

[使用与备份手册](README.html) · [当前开发入口](docs/implementation-prompt.md) · [本轮整理进度](docs/simplification-progress.md) · [历史资料索引](docs/archive/README.md)

八股题意整理与题内拆分已加载到本机正式服务。确认一份新八股原题题单后，最多四道并行整理。分题页面支持逐问作答、跨标签草稿冲突和断线恢复。真实 Agnes 的生成质量和耗时待试用。实施参考
[好问题规范](docs/theory-question-design.md)、[实施与验收计划](docs/theory-question-implementation-plan.md)
和[分阶段执行提示词](docs/theory-question-handoff.md)。

旧设计、执行提示词和原型已归档，旧执行队列已结束，不代表当前功能或待开发任务。当前功能与限制以使用手册、项目规则和实施状态为准。

许可证尚未选定，发布前由维护者决定。
