"""Independent model settings for wording and evidence review."""
from app.core.plugin_api import ModelTaskSettings
from app.learning.theory_design_contract import MAX_PARTS

GENERATION_PURPOSE = 'theory_question_design'
REVIEW_PURPOSE = 'theory_design_review'

GENERATION_SETTINGS = ModelTaskSettings(
    label='八股题意整理',
    prompt=(
        '决定是否需要整理一道已选八股。只处理资料能支撑的考点，保留已有明确作答任务的原题。'
        '生成的新题用于主动回忆，讲解引用冻结参考。按本环节执行规则决定保留、澄清、拆分或资料不足。'
    ),
    contract=(
        '只输出一个 JSON 对象，字段为 format_version（整数1）、action（keep/clarify/split/insufficient）、'
        'shared_context（字符串）、scope_note（字符串）、claimed_coverage（full/partial/unknown）、'
        'parts（数组）、issues（字符串数组）。旧版每个 part 的字段为 key、question、source_points、'
        'evidence_refs、clarification、hint、explanation。source_points 与 evidence_refs 是字符串数组，'
        '其余是字符串。key 从 p1 顺次编号。evidence_refs 只能使用输入中的 reference_ids。'
        'keep 直接返回 {"format_version":1,"action":"keep"}。不写范围说明、小问或讲解。'
        f'clarify 恰好一问，split 2 至 {MAX_PARTS} 问。'
        'structured_wording 为 true 时采用精简形状。小问仅需 key、question、conditions，以及 answer_ids 或 answer_quotes。'
        '没有前提时 conditions 用 []。evidence_refs、source_points、explanation 可以省略。'
        '例如 {"format_version":1,"action":"clarify","claimed_coverage":"partial","parts":'
        '[{"key":"p1","question":"FIFO 会淘汰哪类条目？","conditions":[],"answer_quotes":["淘汰最早进入的条目"]}]}。'
        'conditions 是数组，每项只有 text（简短必要条件）和 source_quote（从冻结原题、章节或参考摘录的原文），最多四项。'
        'reference_excerpt_options 存在时，优先使用 answer_ids（从 1 开始的一至八个编号，整数或对象键原值），'
        '编号就是对象中的键。选择足以回答整问的原文片段，表格问题需要覆盖应作答的各行，标题本身不是答案。'
        '只有确需摘取片段的一部分或没有原文编号才用 answer_quotes，把一至八段连续的冻结原文逐字复制，'
        '不补写主语或省略中间字句。引用须完整保留必要条件、否定和结论。'
        '程序只展示这些答案摘录，shared_context 可省略。'
        '旧输入未启用 structured_wording 时，每个小问提供一至三句对应讲解。'
        'clarification 默认留空。只有确实难懂的题意才提供澄清，澄清不复述答案。'
        'hint 缺省时也填空字符串。小问较多时压缩文字，保留完整 JSON。'
        'clarify 和 split 的 issues 通常填 []。原题标题很宽、参考只支持部分方向时，claimed_coverage 填 partial，'
        'scope_note 用中性措辞说明覆盖的角度。如果材料已能回答原题明确要求的任务，填 full；'
        '没有涵盖题外拓展不算局部覆盖。'
        'insufficient 时 parts 可为空、claimed_coverage 为 unknown，issues 明确说明缺口。'
        '局部覆盖在 scope_note 写清范围。不要输出 HTML 或任务写入指令。'
    ),
    purpose='在不改变原题和参考答案的前提下保留、澄清或拆分问法，生成独立的帮助内容。',
    recommended_tokens=8192,
    token_rationale=f'一次最多 {MAX_PARTS} 个小问，完整返回问法、来源、帮助和讲解。',
)

REVIEW_FINDINGS_RULE = (
    'group_issues 只写会阻止采用的实质问题。候选通过时填 []，不要写认可改写、必要性说明或优点。'
    '每个 parts 项的 issues 也只写会阻止采用的问题；该小问通过时填 []。'
    '仅可选 clarification 有泄题时，只把 clarification_safe 标为 fail，其他检查照常。'
    '该问题已由 clarification_safe 表达，不要再写进 issues 或 group_issues。'
)

REVIEW_SETTINGS = ModelTaskSettings(
    label='八股问法与讲解核对',
    prompt=(
        '独立核对能否采用这组问法。先仅看 learner_view，核对题意、共同前提、事实预设和默认界面泄题。'
        '随后按 answer_view 的题号核对该小问自己的摘录是否足以回答整问。完整答案可出现在主动展开的讲解。'
        '整份 reference 只用于核对证据语境、作答条件和原题覆盖，不能用未选中的原文补齐已展示讲解。'
        '清楚的回忆题无需额外推导。局部覆盖可通过。候选确有缺陷时，指出有问题的题号和原因。'
    ),
    contract=(
        '只输出一个 JSON 对象，字段为 format_version（整数1）、coverage（full/partial/unknown）、'
        'uncovered_points、group_issues、parts。前两个问题列表是字符串数组。parts 中每个输入 pN 恰好一条，'
        '用 part_key 标记小问，值必须与候选的 key 一致。字段为 part_key、clarity、'
        'question_answer_match、source_support、factual_consistency、'
        'no_answer_leak、clarification_safe、issues。六项检查须填字符串 pass/fail/unknown，'
        'clarification_safe 也使用字符串，不使用 true 或 false。issues 是字符串数组。'
        'evidence_review 为 true 时，每项再提供 conditions_preserved（pass/fail/unknown）。'
        'structured_wording 为 true 时，用 answer_refs（整数数组）逐条标出 answer_view 中本小问的编号，从 1 开始。'
        '逐一审核这些已验证原文的含义和完整性，全部支持整问才把每条编号写入 answer_refs。'
        '无需复写 source_quotes。条件缺漏或依据不足填相应 fail 并说明。'
        '旧输入未启用 structured_wording 时，source_quotes 仍填 1 至 8 段原文。'
        f'{REVIEW_FINDINGS_RULE}'
        '单纯的澄清泄题风险使用 clarification_safe 标记。'
        'full 时 uncovered_points 为空；partial 指出未覆盖的范围。已如实标明的局部覆盖本身不是问题，'
        '也不要求补考参考材料中超出原题目标的旁支内容。'
        '无图并不能证明整题覆盖，要比较原题的考查目标与参考、候选题和讲解。'
        '若来源不足，不能用模型讲解补充证据；核对时不直接修订题干，也不生成学习记录。'
    ),
    purpose='核对整道母题的覆盖范围、问答对应、来源与泄题风险。',
    recommended_tokens=4096,
    token_rationale=f'逐项核对最多 {MAX_PARTS} 个小问，并给出具体遗漏和问题。',
)
