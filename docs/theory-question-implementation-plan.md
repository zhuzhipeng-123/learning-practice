# 八股题意整理与题内拆分：实施和验收计划

版本：2026-11-11。状态：仅计划，未实现、未执行本文测试、未接入正式服务。

配套文件：[好问题规范](theory-question-design.md)、[执行交接提示词](theory-question-handoff.md)。
执行优先级：用户最新要求 → 当前项目 [AGENTS.md](../AGENTS.md) → 本计划 → 历史资料。

本计划基于当前工作区源码阅读制定。核查时 HEAD 为 `4359156`，数据库代码版本为 32，
但工作区有大量已存在的已跟踪修改和未跟踪源码；HEAD 不是当前实际功能的完整快照。
后续执行前必须重新核对。本文中的新文件、表、字段和接口均为拟议实现，不是已有能力。

## 0. 交付目标与范围

在用户明确生成新题单后，使用 Agnes 对入选的八股原题逐题判断是否保留、澄清或拆分。
一道母题仍对应一个 task；点入后可包含多个小问。AI 讲解单独保存并按需展示。
不修改飞书原题、question_version 的题干/参考、历史作答和原有复习政策。

完成应能观察到：

1. 新题单照常选题并可立即查看；八股整理在后台进行，失败仍能练原题。
2. 原题清楚时允许保留；复杂题内部拆成通常二至三个小问，共享背景只显示一次。
3. 本次使用的问法在开始作答时绑定，此后刷新、跨天和重试均不变。
4. 小问回答可保存进度；只有明确结束整题才产生一次正式提交、完成计数和评价任务。
5. 评价对照实际问法和可靠原参考，给出分项反馈；局部通过不能变成整题通过。
6. 隐藏讲解不混入原参考和评分证据；曝光、备份、搜索、历史和复盘继续语义一致。
7. 未启用新功能的旧任务、代码题、面试、变种题等保持原行为。

### 0.1 本轮固定范围

| 入口/对象 | 本轮行为 |
| --- | --- |
| 今日明确确认的新八股原题任务，包括按比例抽到的旧题 | 自动安排题意整理；沿用已选来源版本 |
| 自由练习明确抽取的八股原题，随机或按描述选题 | 选题/确认完成后自动安排；不改变选题池与题数 |
| 复习入口复用上述已有任务 | 使用该任务已绑定的原题或整理问法，不再生成 |
| 直接从复习库新建、尚无整理记录的任务 | 本轮继续原题；不扩大自动触发范围 |
| 代码题、代码/八股变种题、面试及派生题 | 不自动整理，保留现有流程 |
| 上线前存在的待练、草稿、已完成和取消任务 | 不扫描、不回填、不重新出题 |
| 来源同步、搜索、页面 GET、状态轮询、跨天恢复 | 不创建整理请求、不调用模型 |

后续若要支持直接复习新建任务或既有题目的主动整理，应另作明确增量，不在本轮顺手扩展。
第一版不做实时连续追问、自适应难度画像、子题独立 FSRS、跨任务问法缓存或全题库批量改写。
可选综合复习保留为设计方向，本轮不自动创建额外任务或新增复习算法。

### 0.2 不变的学习单位

- 列表、每日配额、热力图和复习轮次仍以母题为单位。
- 小问保存的是本题未提交进度，不单独增加 attempt、evaluation_job、review_round 或 valid_review_pass。
- 三个小问全部处理，不等于三个独立复习通过，也不等于整题答对。
- “未答”“明确不会”“资料不足”“答案有误”必须分别记录和展示。

## 1. 已核对的源码入口

开始每一阶段前，重新阅读对应文件和现有测试；不要只照表中名称猜实现。

| 关注点 | 当前文件与事实 | 接入约束 |
| --- | --- | --- |
| 每日新批次 | `app/plugins/today/current_practice.py::draw_daily_batch` 在事务内直接写 task 并保存回执 | 不能只改通用 add_tasks，否则漏掉每日入口 |
| 每日其他入口 | `app/plugins/today/api.py`、`tasks.py::create_daily_plan/fill_daily_plan`、`plan_editing.py` | 已确认的新分配可以接入；单纯改偏好、采用旧批次、读恢复不能整理旧题 |
| 自由分配 | `free_requests.py::allocate_free_request` → `free_practice.py::add_free_practice` | 只接 original+theory，保持选择、短缺、确认和回执 |
| 自由后台 | `free_batches.py::run_batch` 与 `api.py` 直接入口并存 | 两条路径都覆盖；整理失败不能把已成功的抽题批次改成失败 |
| 共用分配 | `app/learning/task_allocation.py::add_tasks` | 也被复习、派生等使用，禁止在这里无条件触发模型 |
| 复习复用 | `app/learning/review_tasks.py::start_review_task` | 保留跨日复用、依据冲突和面试占用保护 |
| 开始作答 | `app/learning/practice.py::start_attempt` | 冻结版本/复习轮；同任务复用唯一未提交 attempt |
| 页面启动 | `app/static/practice.js` 进入 pending 页面即调用 ensureStarted | 新页面必须先确定实际问法，不能晚到结果替换已输入内容 |
| 题干素材 | `practice.js::loadQuestionMaterials` 会重绘 `#question-content` | 新问法使用独立容器，不能被旧素材请求覆盖 |
| 提交 | `app/routes/practice_api.py`、`practice.py::submit_theory/submit_unable` | 继续使用母题提交与服务端时间；保护旧请求哈希 |
| 自动评价 | `app/plugins/assessment/evaluation_jobs.py::_load_job_context/_evaluation_prompt` 当前只读原版本题干 | 新作答附实际问法和逐项原始回答；老请求字节/协议不变 |
| 复习资格 | `app/learning/review.py::independent_pass_facts/independent_pass_eligible` | 正式通过和只读建议应使用同一组附加资格事实 |
| 调度 | `app/learning/review_schedule.py` | 保持 FSRS 参数、毕业门槛和历史政策，检查新增资格对成功/失败投影的影响 |
| 模型执行 | `app/core/model_execution.py`、`model_jobs.py`、`llm_config.py` | 复用 lease、runtime token、冻结输入、429 冷却与限额 |
| 任务注册 | `app/core/plugin_api.py::ModelTaskSettings`、`assessment/plugin.py/plugin.json` | 可添加独立模型任务；无需新业务插件或泛化任务总线 |
| 质量核对 | `assessment/question_quality.py` | 原有规则服务变种和面试；本功能独立核对协议，不改旧协议语义 |
| 迁移/归属 | `app/storage/migrations.py`、`ownership_schema.py`、`app/core/ownership.py` | 增表必须登记归属；旧迁移常量不可改写 |
| 备份 | `app/core/exports.py`、`backup_status.py`、`scripts/restore_backup.py` | 当前新代码只核验匹配 schema 的备份；不能承诺旧包直接用新版本核验 |
| 历史/搜索 | `learning/history.py`、`search.py`、`routes/practice_api.py::saved_answer` | 默认隐藏答案，显式查看记录曝光；兼容父级 answer_text |
| 复盘 | `learning/reflections.py::activity_timeline`、`plugins/reflection/context.py` | 模型必须知道每段用户回答实际对应的小问；不能把生成讲解算用户回答 |
| 打包 | `pyproject.toml` 当前 wheel 仅包含 app、scripts；`scripts/verify_install.py` 检查资源 | docs 中的规范不会自动成为安装包资源，需显式打包 |
| 正式保护 | `app/main.py` 将 RuntimeVersionGuard 作用于 app 目录 | 正式服务在运行时不直接编辑 app 代码 |

## 2. 必须保持的兼容契约

下列任一项失败都阻止验收，不能以“新页面已经能用”为理由忽略。

- 不 UPDATE 原 question_version.prompt/reference_text，不新建子 question/task/review_basis。
- 不改旧新题定义、旧题比例、模块配额、待练排除、短缺说明和任务实际来源。
- 不改变现有 confirmed daily/free 回执的含义；重复原请求恢复原分配。
- 不因 GET、模型生成、打开提示、保存草稿而增加完成数、热力图、复习成功或失败。
- 不用客户端传入的题目 ID、来源版本、时间、参考答案或覆盖判定作为事实。
- 任何错误都先保留已保存回答；超时是结果未知，不能直接当失败重新造请求。
- 旧请求继续使用旧 model_request；新规范只影响新请求，不替换已有自定义提示词。
- 全部外部调用在数据库事务外；只有当前执行者能采用结果。
- 同日多小问仍最多形成一次母题通过；已有曝光渠道、24 小时规则及当前作答曝光语义不变。
- 人工采用、重评、版本冲突、当前复习依据选择、初次学习不补通过等保护继续生效。
- 参考不足或图片依赖不能靠 AI 讲解变成可靠评分依据。
- 停用 assessment 后仍能读取既有题干、保存既有分题作答和查看历史；只停止模型执行。
- 题源更新/删除不改既有整理结果，不删除学习记录，不让小问进入飞书同步流程。
- 同题同标题不同版本/任务不能串答；每份数据均通过稳定 ID 和外键绑定。
- 不迁移掉浏览器现有草稿 key；新草稿不得覆盖原题答文或旧备注。

## 3. 推荐架构和文件边界

采用“母题任务上的整理快照＋一次作答的分项记录”。原题仍是唯一来源事实。
下列为建议拆分，按已有 150 行左右/函数 40 行左右约定合理控制，不为文件数机械拆代码。

### 3.1 常驻部分

- `app/learning/theory_design.py`：快照身份、状态、公开只读投影、是否可开始整理问法。
- `app/learning/theory_design_contract.py`：输入/输出结构与长度校验、确定性格式化、规范加载。
- `app/learning/theory_design_attempts.py`：问法绑定、分题草稿、整题提交适配和覆盖资格。
- `app/routes/theory_design_api.py`：新接口及请求模型，接入现有 resident API router。
- 新数据表归 `learning`；常驻代码不得 import 可移除的 assessment 业务实现。
- 通过既有 runtime registry/capability 判断模型任务可用；不要为了本功能新增插件框架。

### 3.2 模型部分

放在现有 assessment 插件内，新增两个 purpose：

1. `theory_question_design`：逐母题整理和生成隐藏讲解。
2. `theory_design_review`：检查整组小问的覆盖、泄题、问答对应和来源支持。

建议 `theory_design.py`、`theory_design_review.py`、`theory_design_jobs.py` 分担处理器、核对和后台调度。
用 ModelTaskSettings 提供独立默认提示词、契约、模型设置和输出预算。
登记 plugin.json、build_plugin 的 model_tasks 及迁移中的持久归属。
不修改 practice_generation、interview_followup、question_quality 的旧输出契约。

理论作答评价继续使用 `theory_evaluation`，只为新格式请求添加版本标记和附加协议，见第 9 节。
不要复制一整套评价/采用/复习流程。

### 3.3 界面部分

- `app/static/theory_design.js` 只管理新面板、分项草稿和新提交请求。
- 使用已有 `requestJSON`、`savedRequest`、`bindDraft`、安全 Markdown/DOM 渲染与错误展示模式。
- practice.html/practice.js 只增加明确的新格式分支；无整理记录的任务走原路径。
- 保留旧 DOM ID、原题素材、备注、自评、评价、回到复习列表等能力。
- 新面板的 DOM/事件限定在自身容器，不能接管代码题或面试输入。

## 4. 数据模型：两个附属表，不改变母题身份

实施时以执行当天的最新版本加一迁移；核查时预计为 v33，不能覆盖后来已存在的 v33。
以下是字段契约，实施者写正式 SQL 时必须补齐外键、CHECK、唯一约束和必要索引。

### 4.1 `theory_task_design`

| 字段 | 约束/用途 |
| --- | --- |
| id | 服务端生成主键 |
| task_id | UNIQUE、FK task；一任务最多一份本次整理记录 |
| question_version_id | FK；必须等于 task 冻结版本，不取当前题库指针 |
| status | queued/running/ready/insufficient/skipped/failed/interrupted/cancelled |
| generation_job_id | 可空、UNIQUE、FK model_job；跳过时无外部 job |
| public_json | 仅共享背景、问题、来源范围说明、子题键；不得含答案/提示正文 |
| private_json | 隐藏讲解、提示、必要澄清及对应子题键；不向普通状态接口返回 |
| coverage_status | full/partial/unknown；由独立核对与服务器验证后写入 |
| quality_json | 核对证据及关联 review job ID，不作为标准答案 |
| output_hash | 对规范化 public/private/coverage 结果的 SHA-256；ready 后固定 |
| error_code/error_message | 可恢复的安全错误，不能泄露密钥、原始异常或请求全文 |
| created_at/updated_at | 服务端 UTC 时间 |

模型规范正文、版本、哈希、原题证据、模型配置和 rejected output 存入已有 model_request。
ready 内容不允许覆盖；同一任务不提供无限“重新换一种说法”。失败重试保持原输入与配置。
可更新运行状态，不能改写已经被作答绑定的内容。不要让公开接口直接序列化 SELECT *。

### 4.2 `theory_attempt_state`

| 字段 | 约束/用途 |
| --- | --- |
| attempt_id | PK、FK attempt；母题仅有一次正在进行的 attempt |
| design_id | FK theory_task_design；服务端核对属于同一 task |
| presentation | original/guided；开始作答后不可切换 |
| output_hash | guided 必须匹配已核对结果；original 可为空 |
| answers_json | 子题键、状态、用户原文；不存模型答案或客户端题干 |
| draft_note | 本次分题进度一起保存的备注；沿用 20000 字限制 |
| revision | 正整数，服务器并发校验；每次新草稿保存递增 |
| finalized_at | 可空；整题提交成功时填入，此后作答内容不可变 |
| submission_coverage | full/partial/unknown；整题提交时由服务端冻结 |
| submission_key | 可空；用于绑定确定性的父级提交适配，不接受客户端伪造 |
| updated_at | 服务端时间 |

answers_json 的每项：`part_key`、`state`（unanswered/answered/unable）、`answer_text`。
answered 必须有非空用户文本；unanswered/unable 不得伪造已回答文本。
用户改选 unable 时，未提交文本保留在本地可恢复草稿，不能冒充正式答文。
整个 JSON 采用结构校验和总长度限制；明确不会与空白不同。
沿用现有路由预算：最终兼容 answer_text 连同分项标签、分隔符合计最多 30000 字符，
备注最多 20000 字符；新接口和服务适配层都校验，不能每个小问各放宽到 30000。
草稿保存也预检相同的最终答文预算，防止已保存的合法进度最后无法提交；超限提示用户调整，
不截断原文。判断非空可以 strip，但持久化保留用户原始空格、换行和 Unicode。

无整理记录的旧 attempt 不补这张表。original 模式只冻结使用原题这一事实，仍使用旧作答路径。
子题反馈存入已有 evaluation.raw_json 的新格式部分，不另建每个子题的评价任务和复习轮。

### 4.3 迁移与备份

- 新迁移一次性建表、索引并登记归属；失败整体回滚，旧 schema/事实保持原样。
- 更新 CURRENT_REQUIRED_TABLES；不要改 TABLES_V18/V19 等历史基线。
- 使用新的 ownership 注册函数，把两个表归 learning，把两个 purpose 加入 assessment 已有快照。
- 保留已停用/移除插件的全部既有表、资产和归属。
- 导出 counts 必须包含新表；恢复后比对行内容、rowid、外键、快照哈希和未完成分题进度。
- 备份状态需要识别“新分题进度保存但 parent attempt 数没变”的情况，v33 在备份清单记录与数据库同一快照的分题版本摘要，并比较当前版本。这样可以识别归档写入期间保存的新草稿。
- 旧 v32 ZIP 用匹配旧版本工具核验/恢复，在隔离恢复副本上运行新迁移；不要削弱现有 schema 版本检查。
- 新库不能直接交给旧二进制使用。回退代码涉及已新增学习记录时，不能简单恢复旧库覆盖新数据。

## 5. 规范加载、模型输入与输出契约

### 5.1 规范必须真的进入模型请求

以 `docs/theory-question-design.md` 为唯一维护源，不手工复制第二份长期维护的规范。
通过 Hatch wheel force-include 将它打包到 `app/learning/resources/theory-question-design.md`。
源码模式读取项目 docs 文件；安装模式读取包资源。缺失或超限应明确降级/报错，不静默用空字符串。

新请求 config_json 保存 `design_guide_version`、`design_guide_sha256`、`design_guide_text`。
`system_prompt` 实际包含规范正文，prompt_hash 覆盖最终 system_prompt。
旧 model_request 直接返回原冻结内容，不重新加载文档或读取新设置。
核对请求使用该生成请求已经冻结的规范，不能使用刚修改的新文档审查旧请求。

在 llm_config.freeze_request 中仅为两个新 purpose 添加狭窄分支。
若核对重试需要 config_override，把允许集合精确扩为原 question_quality 和新 theory_design_review；
不要开放任意模块覆盖配置。新分支不得改变旧模块 system_prompt 拼接、换行、哈希或 JSON 模式。
检查输入预算时计入规范和完整系统提示，不能只计算原题 JSON。

### 5.2 输入来源

只使用 task.question_version_id 的原题、章节、完整可用参考、reference_ids 和版本校正。
不把全题库、私人复盘、简历、历史答案或密钥送入整理请求。
第一版为文本任务；模型无法读取的图片/附件依赖、缺失材料、超长来源显式跳过，保留原题。
不能截掉来源后仍声称完成整理；不得在出题过程中触发飞书重新同步。

输入保留 `source_id=design_id` 以符合现有 run_module_job 的冻结目标校验。
外部输入中的 ID、正文、标题只当数据；不接受模型新增或更改服务器 task/version 身份。

### 5.3 生成结果 v1

下面展示字段结构，示例内容只演示格式，不能硬编码到运行逻辑。

```json
{
  "format_version": 1,
  "action": "clarify",
  "shared_context": "给定的必要背景",
  "scope_note": "",
  "claimed_coverage": "full",
  "parts": [
    {
      "key": "p1",
      "question": "一个可独立判断主要目标的问题",
      "source_points": ["对应的原题考点"],
      "evidence_refs": ["输入提供的参考标识"],
      "clarification": "只澄清题意的可选文字",
      "hint": "需要时才展示的线索",
      "explanation": "针对该问题的完整 AI 讲解"
    }
  ],
  "issues": []
}
```

- action：keep/clarify/split/insufficient；keep 返回保留决定，parts 为空，不生成讲解或发起核对。
  clarify 恰好一个小问，split 二至八个。规范中的“重述”编码为 clarify。
- clarify/split 必须有完整问题/讲解对；insufficient 可不生成 parts，但必须说明缺口。
- 建议二至三个小问，工程上限八个。
  超过上限应重新组织或返回过大/不足状态，禁止截掉后面的小问造成隐性漏考点。
- 子题键严格为 p1…pn，唯一、连续、顺序固定。服务器分配持久记录身份。
- claimed_coverage 只是一项待核对声明，不能直接赋予评分或复习资格。
- 同时校验字段类型、空白、未知字段/ID、重复问题和长度；不得仅“能 parse JSON”就采用。
- 问题/共享背景/澄清不得携带答案；生成器提供的 safe 布尔值不具有证明力。
- 讲解保持简洁但完整；单母题一次生成，推荐输出预算 8192。
  截断或缺字段是失败，不自动加预算或换模型。所有工程上限集中维护并纳入测试。

### 5.4 独立核对

theory_design_review 一次检查整道母题的全部子题和配套讲解，而非只检查若干孤立小问。
核对者读取完整原题范围、来源/校正和候选结果，独立找遗漏，不仅重复生成者的考点列表。
至少返回：

- format_version、coverage（full/partial/unknown）、uncovered_points、group_issues；
- 每个 part_key 恰好一条检查：题意清楚、问答对应、来源支持、关键事实、是否泄露答案；
- 对 clarification 是否仅澄清题意作出判断；不确定的澄清按提示处理；
- 对失败项给出对应问题及原因。布尔通过但有实质 issues 时不得采用。

来源支持不足或核对不确定不能被解释成“答案错误”。模型核对不等于独立事实验证，
更不能据此把 private explanation 写入 reference_text 或 reference_verification。

P1 需要将核对输出写成固定协议：每个子项用 `part_key` 标识，
`clarity`、`question_answer_match`、`source_support`、`factual_consistency`、
`no_answer_leak`、`clarification_safe` 均为 pass/fail/unknown，另有 issues 字符串数组。
前五项必须全部 pass、group_issues 为空，才可采用；空 clarification 可将安全项视为 pass。
clarification_safe 非 pass 时只允许作为提示返回。任何真实错误不能仅降级成“部分覆盖”继续发布。
coverage=partial 且其余核对通过时可用于局部练习，必须有 scope_note 和 uncovered_points；
coverage=unknown 不发布 guided，保留原题并标记 insufficient。full 必须无未覆盖核心考点。

保留原题只调用一次。需要采用新问法时，每次执行最多：生成一次 → 核对一次 → 按明确意见修订一次 → 再核对一次。
第二次仍不合格则失败/不足并保留拒绝输出。非法 JSON 可直接进入可恢复失败，不能叠加无限格式修复。
每次外部调用及修订前都检查租约、deadline、runtime token 和共享冷却。
重试保持原生成配置/规范以及第一轮核对配置，保留历次审查证据。
不能只依赖 model_request.response_text 留痕：同一个生成 job 重试可能覆盖该槽。
将每次 execution_id、候选/修订摘要及对应核对 job ID 追加到 quality_json，
核对请求 input_json 保存被检查的完整候选；重试不得清空前次记录。
ready 的 public/private/coverage/output_hash 固定，审查历史不向普通状态接口返回。

## 6. 状态机与后台调度

### 6.1 生成状态

| 状态 | 可见行为 | 下一步 |
| --- | --- | --- |
| 无记录 | 原有练习 | 旧任务不补生成 |
| queued/running | 原题可见，提示正在整理；可选择先练原题 | 只轮询；不刷新整页 |
| ready | 显示整理问法/小问，可开始分步作答 | 开始时绑定 output_hash |
| insufficient/skipped | 使用原题；明确保留时直接使用原作答表单 | 原题练习；不自动换来源 |
| failed/interrupted | 显示原题、恢复按钮和明确错误状态 | 显式重试原请求，或先练原题 |
| cancelled | 保留记录，停止派发/采用 | 找回母题后依据原状态明确恢复，不自动新建 |

status GET 只读。模型成功但 HTTP 响应丢失时，轮询应发现 ready，无需再次调用模型。
若 model_job 已 complete 而工作状态未更新，显式恢复采用该已冻结结果；不得重做生成。
ready 前任何中间输出都不能作为可答题干展示。

### 6.2 触发和事务边界

1. 现有服务先按原规则确定任务身份、版本、配额和确认回执。
2. 在同一分配事务中，为符合条件的新八股原题写整理意图，并冻结生成 job/request。
3. 本地可预期问题（未配模型、资料不适合、输入超限）降级为原题，不影响原分配成功。
4. 提交事务后再调度工作线程；不得在线程中复用请求连接，后台自行打开/关闭数据库连接。
5. daily 路由、自由直接入口和自由 batch worker 均在各自提交完成后调度。
6. 重放确认请求只恢复原任务，可调度尚未派发的原 queued 意图，不创建第二个请求。

不要在 @atomic 函数内部 pool.submit，也不要把远程执行塞到 draw_daily_batch 中。
使用现有嵌套 transaction/savepoint，仅对本功能准备失败作可见降级；意外异常必须记完整日志，
不能无提示吞掉，也不能为了可用而跳过身份/版本一致性检查。

专用后台执行器每个进程最多并行整理四道题，每题完成后即可使用。需要采用新问法时，先生成候选，再核对改动；不要阻塞代码题抽取，
不要占用 free_practice 的两个现有 worker 等待全部整理结束，也不改变其他模块的并发策略。
数据库状态/模型租约负责防重，内存 future 不是唯一证据。
只设置 max_workers 不等于队列有界；还要限制本功能未完成 future 数。容量不足时保留 queued 意图，
返回可恢复的排队状态，释放容量后由已有工作循环继续处理，或用户显式恢复原意图。
GET 不派发、满队列不丢任务、不新建模型请求，也不引入全库扫描定时器。
每道题从加入队列开始，生成、核对和可能的一次修订共用三分钟。到期可按原题作答，迟到结果不采用。
正常排队、正在整理、暂未派发分别显示；暂未派发时允许恢复原请求或直接按原题作答。

可以新增一个局部配置 `LEARNING_THEORY_DESIGN_ENABLED` 作为应急停止新生成的开关，
默认启用；关闭只阻止新的派发，已绑定作答、读取、保存和历史必须继续可用。
不创建新的账户、定时任务、自动同步或后台常驻扫描器。

### 6.3 重启和生命周期

- 扩展 resident startup recovery：queued/running 整理转 interrupted，保留原请求；启动不调用模型。
- 状态查询不接管 lease；明确 retry 才恢复失败/中断任务。429 的等待与现有模块共享。
- 用户已选原题、已提交、取消任务或开始面试时，迟到模型结果不得切换其作答界面。
- 可保留迟到输出作诊断，但不能给它创建学习事实、替换绑定问法或重新启动取消的任务。
- 新批次或跨午夜不自动取消旧整理/练习；仍按已确认任务的持久规则处理。

## 7. 问法绑定与接口

以下路径是本功能拟议新增接口；如执行时已有冲突，先修订本计划，不能覆盖旧路由。
使用现有 Database/ReadDatabase/WriteDatabase 与请求头别名，保持 origin/host 防护。

| 方法与路径 | 请求/响应要点 |
| --- | --- |
| GET `/api/tasks/{task_id}/theory-design` | 返回任务及整理状态、公开题干、part_key、output_hash、已核对覆盖和当前绑定模式；不返答案/提示/原始请求 |
| POST `/api/tasks/{task_id}/theory-design/retry` | RequestKey + expected_design_id；恢复同份输入，不接受新题意描述 |
| POST `/api/tasks/{task_id}/attempts`（兼容扩展） | 新增可选 presentation、design_id、output_hash；缺省仍按旧 original 语义 |
| GET `/api/tasks/{task_id}/theory-design/draft` | 仅 active 未提交作答可读当前分题进度；completed 不返回历史答案 |
| PUT `/api/tasks/{task_id}/theory-design/draft` | RequestKey + design_id + expected_revision + answers + note；返回新 revision |
| POST `/api/tasks/{task_id}/theory-design/submit` | RequestKey + design_id + expected_revision + 最终 answers/note/可选程度；全 unable 时包含原 review_choice/expected_review_round_id；一事务提交整题 |
| POST `/api/tasks/{task_id}/theory-design/help` | design_id + part_key + kind（clarification/hint/explanation）；按内容记录曝光后返回 |
| POST `/api/tasks/{task_id}/saved-answer`（兼容扩展） | 显式查看时追加结构化本次题干/分项答案/反馈，保留全部旧响应字段 |

### 7.1 开始前决定模式

- 新页面等待一次状态判断；ready 时自动绑定 guided，或用户主动选择“按原题作答”。
- 仍在生成时显示原题与“先练原题”；未绑定前不开放会被替换的分题输入。
- 旧任务/代码题/面试的自动 ensureStarted 行为保留，不加额外确认。
- 客户端必须先拿到开始请求成功响应再启用新输入；开始请求未确认时保留请求恢复。
- guided 必须绑定服务器 ready 的 design_id/hash；original 绑定后晚到结果不改变它。
- 两个页面抢先绑定不同模式，后到的新请求返回 409 和已绑定模式，不能悄悄切换。
- 已有原题草稿或原题 pending submission 时优先恢复原流程，禁止自动映射为小问答案。
- interview 入口仍以原题为依据；有未提交 practice attempt 时继续受原占用规则保护。

### 7.2 草稿保存

- 每次 PUT 是有版本的进度快照；使用 revision 比较，旧版本新请求返回 409。
- 同 key 重放先返回原回执，不因当前 revision 已提高而失败，更不能把旧内容写回去。
- 原请求恢复与本地后来输入分开；恢复成功仅清除与原 payload 完全相同的本地草稿。
- 保存进度不写 attempt.submitted_at、task.completed_at、first_submitted_at、evaluation 或复习事件。
- 本地草稿以 task/design 为标签页存储键，在同一个快照中按 part 标识分项，连同备注和基线 revision 原子保存；
  复制标签页继承 sessionStorage 时也不能覆盖另一页新保存的内容。
- 不覆盖旧 `learning-draft-*`、`learning-note-draft-*`、未确认提交回执和代码备注。
- 草稿/最终提交 payload 哈希包含 task/design/revision/分项原文/备注/程度/复习选择；
  时间取服务端，不加入会随重试变化的客户端时间。对同 key 不同 payload 返回 409。
- 分题草稿、help 与新格式 saved-answer 响应都使用 Cache-Control: no-store。

## 8. 整题提交：复用原事实流程

第一版在整题保存并评价后展示各小问反馈。不要每输入一个小问就调用一次模型。

### 8.1 完成条件

- 每个必答小问必须是 answered 或明确 unable，不能把空白当不会或答对。
- 有未答项时保留进度，提示继续；可以提供“其余小问暂时不会”这一明确动作。
  该动作不能丢弃已填写文本，需先保留草稿，并让用户看见将记录哪些小问不会。
- 至少一项 answered：走 submit_theory，保存实际文本及明确不会的分项状态。
- 全部 unable：沿用 submit_unable 的程度规则，不造一段假回答。整题覆盖时保留复习依据冲突流程，局部练习保留已有复习依据。
- proficient 仅在覆盖整题且各小问均已回答时可选。全部处理后仍按评价判断，不自动通过。

### 8.2 原子提交适配

按以下顺序实现，整个过程放在一个外层 transaction 中：

1. 以新操作名 `theory_design_submit` 查询原 key 回执；命中就返回原结果。
2. 验证当前 task/attempt/design/hash/presentation/revision，拒绝别的任务或已变更输入。
3. 验证完整 answers，服务端生成确定性的兼容 answer_text；只含用户原文和清楚标明的分项状态。
4. 冻结 theory_attempt_state 的最终分项、备注、覆盖和 submission_key。
5. 使用确定性派生内部 key 调用现有 submit_theory 或 submit_unable；不另写一套完成/入库逻辑。
6. 保存外层回执，一并提交。任一步失败，分项、母题完成、评价 job、复习入库和回执全部回滚。

派生内部 key 使用固定前缀加外部 key 的哈希，避免超长/碰撞及与旧 `submit` 操作冲突。
不得修改没有新数据时 `_submission_payload` 的旧哈希。新请求 key 必须绑定 design、revision 和分项正文。

兼容 answer_text 示例：`[小问 1·用户回答]\n实际原文\n\n[小问 2·明确不会]`。
它用于旧记录展示和搜索；真正分项结构以 sidecar 为准。不得混入模型题干、提示、示范答案或点评。
原题题干与实际小问由独立字段传给评价/复盘，不把它们归到 user_answer。

### 8.3 防绕过必须在服务层

只在新路由校验不够。对已绑定 guided 的 attempt，旧 theory-submit/unable-submit 路径不能绕过分项约束。
在 practice 的提交服务增加局部守卫：guided 必须匹配已验证的 sidecar 最终状态和内部提交标识；
没有 sidecar 或 presentation=original 时保持原分支。新适配层先验证，再在同一事务内调用旧事实服务。
同 key 重放应在当前状态守卫之前恢复既有结果，保留历史重放语义。

不要用客户端字段作为“已经校验”的开关，也不要把内部 key 暴露为可随意填写的授权凭证。

## 9. 评价、复习和其他读取方

### 9.1 新作答评价格式

仅 guided 的新请求增加 `theory_design_format=1`，包含：

- 原题与冻结来源版本；实际共享背景、小问及范围说明；
- 每小问的用户原文/明确不会状态；
- 原参考、版本校正、reference_verification 和原 reference_ids；
- 已核对覆盖及服务端提交覆盖信息。

绝不把 private explanation/hint 当 reference，也不把生成输出的 claimed_coverage 当最终资格。
在 llm_config 中仅为这个带标记的新 theory_evaluation 请求附加分项协议，
保留用户自定义提示词和原固定判据。旧 job 无标记时完全按旧协议运行。
重试使用旧冻结格式；重新评价读取已冻结的实际问法及当前允许使用的版本校正。

结果保留现有 verdict/reference_status/covered_points/missing_points/errors/brief_feedback/evidence_refs，
新格式另有 parts：每个 part_key 的回答状态、判定、反馈及证据。校验子项必须完整且不串题。
模型说整题 aligned 但子项错误/未答/不会、覆盖不完整、参考不足时，不得自动采用为整题通过。
可保存拒绝输出并提示恢复，不能静默改模型结论。资料不足不当作知识错误。

### 9.2 统一复习资格

在 resident 资格事实中增加“实际问法及提交是否完整覆盖母题”的 gate：

- 没有 sidecar 或 original 模式：保持旧逻辑。
- guided：核对 coverage=full、绑定 hash 有效、所有必答项实际回答、无未答/明确不会，
  才可能进入原有独立性/参考资格/版本依据/日期检查。
- partial/unknown 即使人工选择 aligned，也只能保留对本次练习的评价，不增加母题有效通过。
- 人工评价仍可纠正模型；对 full 且实际完整回答的任务，沿用原人工采用规则。
- 页面说明、review_suggestions、record_valid_pass、FSRS 成功/失败投影使用相同资格口径。
- 窄范围练习、缺资料或无法评价不能被投影成母题失败；有可靠证据的实际答错才按既有政策处理。
- 不改变已冻结历史 pass、旧 FSRS 参数、毕业门槛和当天计数规则。

成功资格与失败投影不能共用一个简单布尔值。对 guided 采用如下边界：

| 场景 | 母题复习事实 |
| --- | --- |
| full、全部回答、可靠评价 aligned | 再检查原独立性/依据/日期规则，通过后至多一次成功 |
| full、可靠 needs_review 或用户明确 unable | 沿用原不会/失败规则及复习依据冲突保护 |
| partial，局部答对、答错或明确不会 | 保存本次分项结果；不直接更新母题成功/失败卡片状态 |
| 参考不足、矛盾或评价失败/等待 | 沿用无法评价/等待，不生成知识失败 |

partial 也属于实际练习，可以保留原有初次入库与学习时间记录；不授予成功、不把它误作失败。
不要为了跳过 FSRS 事件而删掉 attempt，或使真实学习时间从历史与后续间隔计算中消失。

### 9.3 帮助与曝光

- 页面 HTML、初始 JSON、状态 GET、日志摘要不包含隐藏答案/提示，不采用“先下发再 CSS 隐藏”。
- help 接口先验证 task/design/part，再在事务中记录曝光，成功后才返回含答案内容；响应 no-store。
- hint/explanation 按母题记录，不能只记录子题导致同母题其他小问被误算独立。
- 仅当独立核对确认 clarification 未披露目标知识时可不记曝光；不确定则按提示处理并明确标记。
- 复用已有 expose_answer/expose_questions，保持现有按 question_id 统计的语义，不另造弱化范围。
- 当前 attempt 提交前看过答案，保持其非独立语义；不能等 24 小时就将同一份辅助作答改成独立。
- 提交后查看记录不能追溯抹掉已经独立完成的既有 pass；后续作答继续受现有曝光窗口约束。

### 9.4 历史、复盘、搜索与停用

- 历史摘要仍一行母题，默认不显示答案；显式 saved-answer 返回当时共享背景、小问、用户回答和反馈。
- 旧历史只有 answer_text 时继续显示，不能因没有 sidecar 报错。
- activity_timeline/每日复盘读取实际小问和分项原文，未答/明确不会分别标识；
  草稿不得计入学习量，AI 讲解不得作为用户知识证据，旧模型复盘冻结请求不重写。
- 搜索继续通过兼容 answer_text 搜索已提交用户内容，不索引 private explanation；结果仍先隐藏答文。
- assessment 停用/代码缺失后，resident 页面、记录、未完成分项保存和备份必须仍可工作；
  模型按钮/派发按现有不可用语义禁用，而非导入可选插件导致应用崩溃。

## 10. 页面交互与浏览器兼容

原题列表不增加多行子任务。进入母题后建议布局：

```text
RAG 测评方法                     小问 1 / 3
必要的共享背景（可随时回看）
当前问题
[回答输入]  [这小问暂时不会]
[保存进度]  [上一问] [下一问]
[没看懂题意] [给点提示] [查看 AI 讲解]
本题备注
[保存整题回答]
原题 / 参考与记录（沿用现有入口）
```

- 明确区分“已保存在本机进度”“未确认保存”“已正式提交整题”。
- 切小问前保存/保留草稿，网络失败不清空；不以翻页动作代表已答。
- 恢复原请求仅覆盖它自己的 UI 状态，不能清除后来输入或另一题的请求 key。
- 进入和轮询不得整页刷新；输入中迟到状态不得替换题干、重置焦点或覆盖文本。
- 保留原题、来源链接、结构化素材失败提示和重试；原素材容器独立于分题容器。
- 模型文本使用安全 DOM/现有 Markdown renderer；HTML、script、javascript URL 不能执行。
- 兼容键盘操作、中文输入法组合输入、窄屏；错误和保存反馈用现有 aria/status 模式。
- 复习入口保存后仍返回原筛选/页码；若被复用的是 guided task，也必须保持这一行为。
- 停用新生成开关仅影响后续派发，不让已绑定页面退回单输入框或丢失子题记录。

## 11. 分阶段执行顺序

每阶段结束都记录：改动文件、实际测试命令、通过/失败、未验证项和下一阶段入口。
没有完成本阶段验收不能宣称整项功能完成。不要一次改完所有模块再第一次运行测试。

### P0：确认基线与隔离环境

- 重新读 AGENTS、两份设计文件、当前 git status、实际入口和下面的旧回归。
- 记录当前源码清单/哈希；区分既有修改和本次变化。禁止 reset/clean/stash 用户工作。
- 在经过核验的隔离源码副本开发并先初始化 Git；副本必须包含当前未提交及必要未跟踪源码。
  单纯 checkout HEAD 会遗漏现有功能，不可作为本轮起点。不要复制真实 data/.env/local-config/备份/日志。
- 隔离环境设置临时 LEARNING_DATA_DIR、空或明确合成模型凭据、空来源配置，禁止真实网络服务调用。
- 验证导入的 app.__file__ 属于隔离副本；不能因复用 editable 环境而导入正式源码。
- 在隔离环境运行一次现有完整 scripts/check.py 基线。失败先记录，定位是否本轮前已有；不要顺手大修。

验收：隔离目录、数据目录、解释器与基线结果明确；正式源码/数据/8000 服务未被改动。

### P1：冻结产品契约、规范加载和纯校验

- 实现规范加载/包资源方案、生成/核对/分项答案的数据校验和确定性格式化。
- 将本计划状态/接口定义转成实际函数边界，补充有意义的合法/非法样例。
- 若必须调整字段或边界，先同步计划并解释依据，不自行删除难做的验收项。

验收：完整文档进入模拟请求；有效/无效结构被正确识别；相同输入格式化结果稳定，无外部调用。

### P2：附属表、迁移、归属与备份

- 增量迁移两个表，约束 task/version/design/attempt 绑定及 finalized 不可改写。
- 注册归属、required tables、备份状态进度识别；保留全部旧迁移。
- 合成 v32 库迁移、重复迁移、失败回滚、停用插件导出/恢复测试。

验收：旧事实逐行不变；新表导出 counts 与恢复内容一致；迁移失败没有半套结构。

### P3：模型注册、冻结请求、独立核对和 worker

- 新增两个 assessment purpose，独立设置；复用原模型执行器。
- 实现最多一轮修订、冷却、预算、执行权校验、原请求恢复与安全错误。
- 此阶段只通过合成服务调用驱动，不接正式题单触发。

验收：T01–T10，以及 T16–T24 的 worker/模型执行层故障场景；
需要题单、取消、页面或提交入口的端到端部分在 P4/P5/P7 补齐，不能在此提前标记通过。
旧模型协议/提示词/请求不变。

### P4：新题单后台接入与只读状态

- 覆盖当前 daily 明确分配、free direct/batch 两条路径。
- 准备请求在事务内，调度在提交后；保留已成功抽题，不因整理失败重抽。
- 实现无模型/停用/资料不足降级、startup 中断标记和显式恢复。

验收：开启新功能的混合代码/八股题单保持原数量和身份；GET 零生成；重试/跨日/多标签不重复。

### P5：问法绑定、分项进度与整题提交

- 实现模式绑定、revision、草稿恢复、整题提交 adapter 和服务层绕过保护。
- 一份母题最终仅一次 submit；保存失败事务回滚，不损坏原草稿。

验收：T25–T37；重新打开数据库核对真实持久化；原代码/单题提交 payload 和回执仍兼容。

### P6：评价、复习、曝光和证据读取

- 新评价格式、分项校验、共享复习资格 gate。
- 显式讲解曝光、历史实际题干、复盘原始证据、搜索与备份状态衔接。

验收：T38–T51；局部通过、提示后回答、来源不足不能变成整题独立通过，旧学习政策不变。

### P7：页面与请求恢复

- 新增局部面板，接入 P4–P6 接口，保持旧页面分支和脚本顺序。
- 补 Node 行为回归，并在隔离服务上做真实浏览器验证。

验收：第 13 节场景；桌面/窄屏、保存失败、迟到状态和复制标签页均保留输入。

### P8：跨功能验收、打包与交接

- 运行新增与相关旧回归，最后完整 scripts/check.py。
- 构建 wheel，在源码目录外新环境安装核验；模拟模型检查请求里确实有规范正文。
- 复查 diff 只涉及本功能；同步 AGENTS、README.html/README.md、IMPLEMENTATION_STATUS。
- 写实际完成项、测试证据和未验证项；不得把合成响应称为真实 Agnes 质量验收。

验收：全部必要检查通过；交付可审查代码和状态说明。正式加载/真实模型试用另见第 15 节。

## 12. 自动化测试矩阵

以下是必须覆盖的行为，不要求每行机械对应一个函数。测试使用合成数据、固定时钟、
独立磁盘连接和外部服务替身；不能 mock 掉保存、事务、校验或复习资格本身。
建议新文件按 contract、jobs、attempts、evaluation、integration、backup 分组，复用 tests 中既有 fixture 模块。

| 编号 | 场景 | 必须断言 |
| --- | --- | --- |
| T01 | keep/clarify/split 合法结果 | 核对后可用；单母题身份不变；私有讲解独立 |
| T02 | 缺问题/缺讲解/空白/错误类型/未知字段 | 不发布；原题可练；保留失败诊断 |
| T03 | 子题重复、未知/重复 key、超数量 | 拒绝完整结果；不截断部分采用 |
| T04 | 参考 ID 伪造、错误来源版本 | 拒绝；无学习或参考写入 |
| T05 | 指令注入/HTML/script/危险 URL | 不执行，不影响固定契约，展示安全 |
| T06 | 文档内容/模型设置修改 | 新请求变化；同请求重试正文、哈希和配置仍旧 |
| T07 | 文档缺失/空白/超预算 | 明确失败/降级，外部调用次数为零 |
| T08 | 超长来源、图片依赖、附件未完整 | 不截断冒充完整，不触发远程对齐 |
| T09 | 一轮核对失败后修订 | 最多四次外部调用，审查依据与拒绝输出可追溯 |
| T10 | 两次失败/JSON 截断/核对漏子题 | 不发布，保留原请求可恢复 |
| T11 | 新 daily 含代码和八股 | 与原分配同 task 数/版本/配额/旧题比例，只有适用八股有整理 |
| T12 | free direct/batch，random/topic | 两条路径均触发；原抽题确认和短缺语义不变 |
| T13 | code/variant/interview/旧任务 | 无新增整理请求；原流程可用 |
| T14 | GET/刷新/恢复/搜索/跨天 | 零新增模型 job/任务；已有冻结结果不变 |
| T15 | 同确认 key 重放、去重到活跃 batch | 回原批次；最多一份 design；不因模型失败重新选题 |
| T16 | 进程死在确认提交后、调度前 | 意图可恢复；无需重新分配 task |
| T17 | 模型成功、响应丢失 | 状态查到原结果；重复恢复不再调用完成的生成 job |
| T18 | job complete、工作状态未更新 | 从原结果完成恢复；不生成第二份题干 |
| T19 | 429 与 Retry-After | 跨模块共享冷却；未到时间不调用；之后显式重试 |
| T20 | 认证/网络失败 | 安全错误；任务/草稿保留；无无限自动重试 |
| T21 | lease 到期，旧/新 worker 竞争 | 旧执行者不能采用、覆盖或清除新结果 |
| T22 | 取消/完成/改用原题时模型才返回 | 不替换作答、不新建学习事实、不复活任务 |
| T23 | assessment 停用/运行期结束 | 不派发或采用迟到结果；已有记录仍可读写备份 |
| T24 | 整理长时间运行/队列满，同时操作代码题/评分 | 其他操作可完成；无远程事务/全局锁；未派发意图可恢复 |
| T25 | guided 开始绑定 | task/version/design/hash 全匹配；只建一个未提交 attempt |
| T26 | 两页绑定 original/guided 冲突 | 第一份模式固定；后者明确 409，输入保留 |
| T27 | 原题草稿/旧 pending submission | 原请求恢复；不自动拆分/覆盖用户文字 |
| T28 | 分题保存后退出/重启/跨天 | 原背景/题干/答案/备注/revision 可恢复；不计正式学习 |
| T29 | 两页用同 revision 新写入 | 最多一份成功；另一份 409；不得最后写入者静默覆盖 |
| T30 | 旧草稿请求重放，已有较新草稿；同 key 改正文 | 原 payload 返回旧回执且不回滚新状态；不同 payload 返回 409 |
| T31 | 未答/明确不会/回答空白 | 状态区别正确；未答不能默默提交；不会不造答案 |
| T32 | 全 answered / 混合 unable / 全 unable、总长度边界 | 一次母题完成；旧提交/依据冲突语义；原文准确；不截断或绕过总预算 |
| T33 | 篡改子题键、task、design、hash | 在写入前拒绝，无跨任务串答 |
| T34 | 直接调旧 theory-submit 绕过分项 | guided 拒绝；旧任务/原题模式仍接受旧协议 |
| T35 | 外层或内层回执写入故障 | 所有事实/分项最终态整体回滚；重试只完成一次 |
| T36 | 提交成功后 HTTP 丢失/用户继续输入 | 原 key 恢复，不重复计数，不清除更新草稿 |
| T37 | 提交后修改、取消找回、版本更新 | 已提交快照不可改；按原生命周期保留来源和结果 |
| T38 | 实际问法不同于原题 | 评价请求包含真实共享背景/小问/用户原文 |
| T39 | 评分输入检查 | 没有 AI explanation/hint 冒充 reference/user_answer |
| T40 | 漏子题、串 key、分项失败却整体通过 | 拒绝不一致评价，保留原已采用结果 |
| T41 | full/partial/unknown、未答/不会、参考不足 | 按第9.2节分别核对成功与失败；partial 局部失败不惩罚整题，full 明确不会沿用旧规则 |
| T42 | 人工采用/较早模型迟到 | 新人工结果不被覆盖；partial 人工通过不绕过母题资格 |
| T43 | 旧冻结评价/自定义 prompt | 重试精确保留；没有新 format 字段的旧回执不被要求新 schema |
| T44 | 展开提示/讲解/历史 | 返回正文前记录母题曝光；初始 HTML/GET 无私有文本 |
| T45 | 纯澄清与不确定澄清 | 前者可不曝光；后者按提示处理，不能靠生成器自报安全 |
| T46 | 23:59h/24h/24:01h、同 attempt 曝光 | 与现有真实时间窗口一致；当前辅助作答不能等待后变独立 |
| T47 | 提交后查看答案、同日多个小问 | 既有独立通过不追溯撤销；同日母题计数不膨胀 |
| T48 | review_suggestions 与实际采用 | 相同输入给出相同资格；FSRS 成功/失败处理一致 |
| T49 | 十个合成学习日混合新旧格式 | daily/free 分开，初次不补通过，毕业/维护/失败回巩固规则不变 |
| T50 | 历史/搜索/复盘 | 一行母题，显式查看曝光；用户原文与模型内容分离，未答不算错误 |
| T51 | 复习入口复用 guided task | 不重生问法；保存返回原过滤/页码；版本冲突保护仍在 |
| T52 | v32 迁移/重复迁移/失败回滚 | 旧表数据及关键回执不变；新表/归属一致 |
| T53 | 含进行中/已提交分项的备份恢复 | 行内容、rowid、关联、规范及问法哈希一致 |
| T54 | 缺归属/缺新表/篡改 manifest | 导出或核验明确失败，不能忽略新表 |
| T55 | 只更新分项进度，行数未增 | 备份状态识别有较新进度 |
| T56 | 停用/移除 assessment 后恢复 | resident 仍能显示/保存已有分项，备份不丢数据 |
| T57 | wheel 在源码目录外安装 | 规范资源存在且确实进入模拟模型请求，静态脚本可用 |
| T58 | 本功能配置关闭 | 不再派发新调用；已绑定作答、历史和保存照常 |
| T59 | 完整服务重启与磁盘重开 | 使用独立连接核对最终记录，不只检查 HTTP 200 |
| T60 | 请求头/Origin/Host/缓存安全 | 沿用拒绝边界；私有帮助/答案 no-store，无脚本注入 |

### 12.1 必须保留并运行的已有回归

以执行时实际文件为准，以下文件核查时均存在：

- 分配/持久：test_current_practice.py、test_daily_mix.py、test_daily_ratio_api.py、test_daily_preference_separation.py、test_practice_carryover.py、test_free_batches.py、test_free_confirmation.py、test_free_request_contracts.py。
- 保存/复习：test_save_integrity.py、test_question_notes.py、test_practice_review_controls.py、test_review_basis_choice.py、test_review_adversarial.py、test_review_acceptance.py、test_spaced_review.py、test_ten_day_acceptance.py。
- 模型：test_model_modules.py、test_model_plugins.py、test_model_recovery.py、test_model_job_leases.py、test_model_budget_adversarial.py、test_question_answer_quality.py、test_practice_variants.py。
- 兼容：test_interview_conversation.py、test_interview_references.py、test_structured_materials.py、test_source_provenance.py、test_learning_ux.py、test_daily_checkin.py。
- 归属/资源：test_plugin_ownership_backup.py、test_plugin_matrix.py、test_exports.py、test_restore_backup.py、test_export_capacity.py、test_runtime_config.py、test_route_dependencies.py。
- Node：全部 tests/browser_*.cjs；重点保留 browser_request_regressions、browser_draft_safety、browser_practice_decisions、browser_today_recovery、browser_practice_queue、browser_review_materials。

不得通过删断言、把失败标 xfail、全局关闭新功能或 mock 核心事务来获得绿色结果。
旧流程回归与“新功能开启的混合场景”都必须覆盖。

## 13. 真实浏览器验收

Node 脚本不能替代真实浏览器。只在隔离服务/合成数据库/模拟外部服务上执行。
新增或改变 UI 时沿用项目 frontend-design 技能和既有视觉风格；浏览器使用已安装工具并先读其技能。

1. 桌面与约 390px 窄屏查看一题/三小问，背景、输入、按钮、原题和状态均可理解且不横向溢出。
2. 每日生成混合题单，代码可立即练；八股后台延迟时选择原题，迟到结果不替换输入。
3. ready 的分题练习自动绑定，输入中文、换行、emoji、HTML 字面量，切题/保存/重开逐字一致。
4. 保存进度时断网/超时/响应丢失，恢复原请求；之后新输入保留。
5. 复制标签页，两页分别编辑同一小问，服务端版本冲突清楚，双方未提交文字都能取回。
6. 整题未答、混合不会、全部不会、正常回答四条分支，显示的完成与评价语义准确。
7. 提交最后一步丢响应后刷新/重启，恢复同一次提交，热力图/复习只变化一次。
8. 查看提示、讲解、原参考和已存回答，曝光提示与实际资格一致；开发者网络面板确认初始请求没有答案正文。
9. 模型评价失败，已存分项可查看；重评及人工采用后原历史保留。
10. 复习筛选列表 → 复用 guided task → 保存 → 回同一筛选页码，保留刚保存提示。
11. 同时操作代码题、自由抽题、每日评分、搜索和复盘，验证没有全局锁控或整页刷新丢稿。
12. assessment 不可用、模型未配置、功能开关关闭时分别检查降级和旧记录可用性。

记录每条结果、截图/必要日志和使用的模拟服务；不在截图里使用真实题库或凭据。

## 14. 验证命令与证据

以下命令在隔离源码根目录、已验证导入路径的 Python 3.12 环境执行。
首次安装依赖沿用 uv.lock；如需安装，不修改锁文件或新增依赖。

```powershell
uv sync --locked --dev
uv run --locked python scripts/check.py
```

开发阶段按实际新增文件选择测试，例如（新文件名可按阶段确定）：

```powershell
uv run --locked python scripts/check.py -- tests/test_theory_design_contract.py tests/test_theory_design_attempts.py -x
```

该共享入口仍会运行 Ruff 和全部 Node 脚本，pytest 参数只收窄 Python 用例。
完成所有阶段后再次执行无参数完整检查；失败必须定位，不能只跑新用例宣称无回归。
随后使用项目现有构建方式生成 wheel，并在新环境、源码目录外执行安装验证。
检查导入路径、包内 Markdown/静态资源及模拟请求正文，不能只检查 ZIP 里有文件。

测试使用 tests/conftest.py 的隔离约定；新增后台 worker 需在测试 teardown 中等待/清理本次 future，
不得让后台线程在数据库关闭后继续写。所有真实外部边界用替身，最好另加网络禁止探针。
证据写入隔离目录的 ignored runtime 路径，不复制密钥/正式学习库；不要积累无用途的大量数据库。

每阶段证据模板：

```text
阶段：P?
基线/本轮文件：
命令与退出状态：
验证的关键事实：
模拟的外部边界：
浏览器/打包结果：
尚未验证：
遗留问题及下一步：
```

## 15. 模型质量小样本、正式加载和回退

### 15.1 软件正确性与生成质量分别验收

合成响应只能证明流程和保护规则，不能证明 Agnes 会写出好题。
代码验收后可准备约 10–20 道脱敏样例：清楚题、标题题、缺背景题、多个考点题、
参考不足/矛盾题、材料依赖题、已有明确问法题。先展示具体样本和预估调用上限，再取得真实调用授权。
按每题生成+核对、最多一次修订估算，十题最多约四十次外部调用；重试另计，不承诺免费或固定耗时。

人工逐项检查：理解题意所需信息是否齐全、是否冗长、是否泄题、是否保留考点、
拆分是否自然、讲解是否正确、有没有把未经核实的参考错误扩写成更确定的结论。
至少记录实际成功/失败/不足、调用数和修改原因，不只报告平均分。
用户延迟后能否独立解释属于后续学习效果观察，不作为这次代码通过测试的既成结论。

### 15.2 正式加载是单独阶段

本计划及执行提示词授权的是实现和隔离验证，不自动授权重启正式 8000 服务、迁移正式库、
真实飞书/Agnes 调用、Git commit/push 或发布。遵守 AGENTS 中的正式加载规则。
准备好具体代码 diff、迁移说明、新鲜备份与恢复副本演练证据后，才请求正式加载授权。

上线后若发生问题，优先停止本功能的新模型派发并继续使用已冻结任务和原题流程。
已经有新格式学习记录时，不得用旧备份覆盖现库来“回滚”；先备份当前全部数据，制定保留新增记录的恢复方案。
不删除新表或改写已提交答案。仅在尚无任何新格式写入且满足既有恢复流程时，才讨论旧快照回退。

## 16. 最终验收清单

P8 的实际证据见隔离副本的 [最终验收与 60 项场景对照](../.runtime/theory-design/p8-acceptance.md)。

- [x] 好问题规范真实进入生成和核对请求，且已打包和冻结。
- [x] 自动触发只覆盖约定的新八股原题；未重新选题、未改原题/参考。
- [x] 母题内部拆分，进度/完成/复习计数保持母题单位。
- [x] 问法绑定后不可变，迟到结果和跨标签请求不覆盖输入。
- [x] 分项进度、最终提交、失败恢复和磁盘重开均有验证。
- [x] 自动评价使用实际问题及可靠证据，旧请求协议和用户 prompt 保留。
- [x] 局部覆盖/不会/提示辅助不能冒充整题独立通过；评价不足不会误判知识错误。
- [x] 隐藏讲解不提前传到浏览器，查看时曝光口径一致。
- [x] 备份/恢复/停用插件/安装包资源全部通过。
- [x] 相关旧回归、新功能开启的混合回归、完整检查和真实浏览器均通过。
- [x] 文档描述的是实际功能，记录明确区分合成验证、真实模型质量和未验证项。
- [x] 未获得授权前，正式数据/服务、真实外部调用和发布未操作。

以上全部必要项完成后才可称“实现与隔离验收完成”。不能承诺绝对没有任何未知回归；
应以已覆盖场景、实际证据和明确限制说明兼容性。
