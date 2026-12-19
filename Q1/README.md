# 面向大学生的个性化 NLP 学习助手

这个目录实现 Project 1 Q1（2），用于构建中文教学 SFT 和偏好数据。教师讲解保留必要的英文 NLP 术语、公式和代码。当前代码支持 macOS 和 Linux，使用 Python 3.9 或更新版本。默认流程使用 Python 标准库。源码内不写注释。

## 正式数据

查看[训练数据与格式](docs/dataset.md)及[正式合成和验收记录](docs/formal-release.md)。正式筛选依赖见 requirements-release.txt。下方离线演示独立运行。

## 先验证流程

```bash
python3 -m unittest discover -s tests -v
python3 -m edu_synth demo --scenes 80 --run-dir runs/demo
```

离线演示使用固定样例检查数据处理和筛选逻辑。生成物在 `runs/demo/fixture_dataset/`，只供开发和验证，请勿纳入训练数据。演示不会联网或计费。

## 分开生成 SFT 和偏好对

新流程用 `--sft-only` 先生成完整的教师回答。经复核后，`edu_synth.preference` 独立读取 SFT 和对应元数据。默认只输出 C 组，加入 `--experiment` 才进行三组比较。下方以已有知识库为例，命令中的 10 是同一账本的累计上限。

```bash
python3 -m edu_synth pilot --sft-only --scenes 24 --budget 10 --provider dashscope --judge-provider dashscope-plus --run-dir runs/sft-pilot --ledger-file runs/live/api.sqlite --reuse-knowledge-from runs/live
python3 -m edu_synth.review runs/sft-pilot/pilot_dataset
python3 -m edu_synth.preference runs/sft-pilot/reviewed_pilot_dataset --run-dir runs/preference-pilot --budget 10 --ledger-file runs/live/api.sqlite
```

Plus 按当前教学任务复核 Chosen。Flash 根据教学缺陷重写回答，答案泄露、过度解释、弱诊断、缺少例子、笼统反馈分别使用出题、提示、诊断、讲解、反馈场景。评价与难度调整仍可用于 SFT。程序检查两份答复的事实和教材依据，随后两次匿名换序比较。只有事实检查通过、两次均支持 Chosen 且都识别预期缺陷的样本才进入自动候选。平局、矛盾标注和比较失败都不能自动通过。输出在 `C/preference/` 和 `C/metadata/`。程序继承原始划分，不会重新划分同一知识单元。

实验模式下，A 组用机械修改和 Flash 评审，B 组用 Flash 改写和 Flash 评审，C 组复用 B 的同一份改写并由 Plus 评审。实验通过 `--selection` 指定 JSON 清单，键为场景 ID，值为对象。出题对照须提供核验过的 `key`，提示对照须提供离题背景 `extra`，其余可用空对象。三组有相同输入，不能叠加用于训练。复核结论见 [偏好实验报告](docs/preference-trial.md)。

## 原有联合生成流程

1. 使用 `python3 -m edu_synth sources --download --run-dir runs/experiment` 获取清单里的公开 Markdown。程序只下载所列文件，不遍历整站。生成时请使用同一个运行目录，或复用已完成的知识库。
2. 在运行环境配置 `DASHSCOPE_API_KEY`，切换百炼地域或业务空间时配置 `DASHSCOPE_BASE_URL`。DeepSeek 可用 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_BASE_URL`。密钥只从环境变量读取，不出现在命令行参数、提示词或日志中。
3. 带预算运行试验和正式生成。以下 `2` 和 `25` 是命令示例，请替换为实际授权的上限。百炼用人民币，DeepSeek 用美元。同一 SQLite 账本使用累计预算。

```bash
python3 -m edu_synth pilot --scenes 80 --budget 2 --run-dir runs/experiment
python3 -m edu_synth run --budget 25 --max-scenes 3500 --run-dir runs/production --ledger-file runs/experiment/api.sqlite --reuse-knowledge-from runs/experiment
python3 -m edu_synth audit --run-dir runs/production
```

新目录可以复用已完成的知识库和用量账本。知识库复用时校验来源清单、记录哈希和分组划分。场景、评分和训练导出仍单独保存。复验示例使用新目录。旧版结果仍可直接进行离线复核。

```bash
python3 -m edu_synth pilot --scenes 40 --budget 10 --provider dashscope --workers 10 --run-dir runs/recheck-40 --ledger-file runs/live/api.sqlite --reuse-knowledge-from runs/live
python3 -m edu_synth pilot --scenes 24 --budget 10 --provider dashscope --workers 10 --run-dir runs/recheck-24 --ledger-file runs/live/api.sqlite --reuse-knowledge-from runs/live
python3 -m edu_synth audit --run-dir runs/recheck-24
python3 -m edu_synth.review runs/recheck-24/pilot_dataset
```

默认使用百炼 `qwen3.7-flash`。若试跑表明评分需要升级，可以为下一次试验指定 `--judge-provider dashscope-plus`。已有 DeepSeek 账户时可使用 `--provider deepseek`。对应接口和单价可查阅[百炼 Chat API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions/)、[Flash 价格](https://help.aliyun.com/zh/model-studio/qwen3-7-flash)、[Plus 价格](https://help.aliyun.com/zh/model-studio/qwen3-7-plus)和 [DeepSeek 价格](https://api-docs.deepseek.com/quick_start/pricing/)。校对地域与价格后再执行。程序按配置估算预算，采用较保守的 token 预留，最终费用以平台账单为准。若服务返回 `Arrearage`，需在对应阿里云账号处理账单或额度后才能续跑。程序预算还未用完时，平台仍可能因为账号状态拒绝请求。

API 输出按字段验证，对暂时性故障重试。独立请求有缓存，完成的场景保存在磁盘。使用同一目录并保持代码、Prompt、来源清单和配置不变即可续跑。修改 Prompt、模型、来源或选择规则后使用新目录，以免混入旧结果。来源相同且分组兼容时可直接复用知识标注，否则重新获取教材或复制 `source_cache/`。如果额度或场景上限先到，程序保留进度并返回非零状态。只有质量筛选后的数量达标，正式命令才返回成功。重跑时可以提高已授权的累计费用或场景上限。

## 三步数据流程

| 步骤 | 实现 | 参考方法及项目改编 |
|---|---|---|
| 知识单元 | 从固定版本的教材切分原文，保留章节、出处、作者、许可和原文哈希。由模型选择证据编号，再从清洗后的原文取回对应片段，记录知识点、学习目标、常见误解、掌握标准和先修要求。 | [Easy Dataset](https://github.com/ConardLi/easy-dataset) 的标题切分和领域标签树。增加 NLP 教学字段。借鉴 [DataFlow](https://opendcai.github.io/DataFlow-Doc/en/guide/textpipeline/) 的独立清洗、去重算子，本实现用字符三元组检测近重复。 |
| 生成与核验 | 区分教材知识点的门槛、学生目前的水平、当前活动需要的推理和后续练习难度。基础活动要求单步理解或计算，中级要求两步应用或具体诊断，高级要求迁移或综合推理。难度调整场景用可见作答支撑升难、维持或降难。程序组装对话、写入请求和任务焦点，独立检查后可按意见重写一次并复审。约 40% 场景计划为多轮对话。部分分类指标任务用精确分数核验。 | Matrix 的角色分工和任务串联改为 Python 并发和持久化场景 ID。借鉴 [Self-Instruct](https://arxiv.org/abs/2212.10560) 的种子任务扩展、[DEITA](https://arxiv.org/abs/2312.15685) 的难度控制思想与 [NaturalThoughts](https://arxiv.org/abs/2507.01921) 的难度、多样性与冗余标注。项目把推理策略标签改为教学策略，省略 NaturalReasoning。 |
| 筛选与导出 | SFT 按教学行为和难度分组。偏好对共享学生历史和答复主体，只改一个教学动作。支持提前给答案、保留错误定位和改法并省略成因、删去引导步骤、换成难度不合适的完整练习、改为通用反馈。两份答复都必须通过事实检查，匿名比较交换 A/B 顺序进行两次，两次都必须支持 Chosen。Rejected 不进入 SFT。 | [AIR](https://arxiv.org/abs/2504.03612) 的独立评分、优选回答绝对质量与适中分差。项目采用单处编辑构造教学对照。分差超出 2–3 分时，只在 Chosen 分数不低于 Rejected 且换序盲评均确认同一类缺陷时保留。教学对照和双评是本项目改编。评分方差仅供报告分析。 |

教学行为覆盖讲解、出题、提示、错误诊断、学习评价、反馈和难度调整。场景内的学生作答是合成数据。对出题和提示，评审单独判断回答是否透露学生应自行得出的结论，程序也核对其中是否直接出现内部参考答案。公式 JSON 转义导致的控制字符会触发拒收。尤其要抽查多轮对话前后一致性、复杂答案是否被证据支持、Judge 是否过于偏好较长的回答，以及不同知识模块的通过率。模型给出的标签和分数是自动评估记录。原文证据检查只确认引文存在，多数样本的事实质量仍取决于模型评估和人工抽查。

五类偏好对都按教学行为确定判断标准。每次评审分别检查 A 和 B 是否达标，只有一个达标时程序才判定胜方。两次换序评审须支持同一个回答并确认双方的事实可靠性。缺陷类型由预先选取的检查项决定，无法据此声称评审独立发现了缺陷类别。弱诊断对照保留学生错误原文和改法，只在优选答案中解释成因。难度调整的两份回答共享学生表现、题面和基础设问，较难版本增加迁移或推理要求。通用反馈由模型结合具体主题生成。出题和难度调整类的优选回答还单独检查题干是否完整、是否实质重复已有题目，以及难度调整理由能否从学生表现得到支持。试跑结果记录在 [扩量前复验报告](docs/pilot-readiness.md)。

默认去重按输入指纹和字符三元组进行，能捕捉改标点和多数轻微改写。若需要更接近 DEITA 的语义去重，可安装 `python3 -m pip install -r requirements-semantic.txt`，在配置 `semantic_dedup.local_model` 中填入已下载的多语句向量模型目录，再用 `--config` 传入该配置运行。离线演示不会加载向量模型。建议根据抽样的重复对调整 `semantic_dedup.threshold`。

## 输出

| 文件 | 内容 |
|---|---|
| `knowledge_units.jsonl` | 带来源的知识单元与教学标注 |
| `knowledge_rejections.jsonl` | 未入库的片段和原因 |
| `scenarios/` | 场景、状态、候选回答、核验与修订记录 |
| `prompt_snapshots/` 和 `api.sqlite` | 已使用的 Prompt、模型请求响应、缓存及费用记录，勿直接上传 |
| `dataset/sft/{train,validation,test}.jsonl` | `messages`，最后一轮 assistant 是目标回复 |
| `dataset/preference/{train,validation,test}.jsonl` | 同一 `prompt` 以及 `chosen` 和 `rejected` 两个 assistant 回答 |
| `dataset/metadata/` | 行号映射、来源、状态、评分、偏好理由和筛选记录 |
| `dataset/summary.json` | 样本数、任务与难度分布、通过率、划分检查、token 及费用估算 |

真实试跑的导出放在 `pilot_dataset/`。正式目标为 1,350 条 SFT 和 675 对偏好数据，训练集目标 1,080 条和 540 对。知识点组和重复来源在场景生成前分到约 80% / 10% / 10% 的集合，训练与评测全过程保持同组。覆盖试跑按约 60% / 20% / 20% 分配场景，增加验证和测试样本的候选机会，知识库归属保持不变。正式运行按原目标分配，首 300 个场景后按各集合的缺口和观察到的通过率调整偏好候选的比例，优先补生成覆盖不足的操作。导出优先覆盖各操作，剩余配额由通过筛选的其他类型填补。操作配额是抽样目标，实际类型缺口以报告为准。最终应检查报告里的 `targets_met` 和 `training_minimum_met`，并抽查验证集和测试集。动作、语言、目标数量和评分门槛可在 `config/project.json` 配置。训练导出的 JSON Schema 在 `schemas/`，中间记录由 `edu_synth/contracts.py` 即时校验。后续 SFT 的训练脚本需要限制 loss 在最终 assistant 目标上。此目录未包含 Q2 的训练实现。

首次试跑的费用和时间还包括知识库的标注。估算正式生成量时，报告分别列出 `sft_eligible_yield`、`preference_pair_yield` 和各角色费用。新版还记录场景检查失败项、偏好对停在哪一道筛选、适中分差和双评例外的样本数，并分别显示本次与共享账本的累计估算费用。试跑结果用于评估做法和定位质量问题。正式规模生成前应抽查不同任务、难度及教学缺陷的样本。保留了学生初始状态和生成过程中已观察到的状态，供后续 Q3 设计记忆和学习进度样例使用。

## 离线复核

运行 `python3 -m edu_synth.review <数据集目录>` 检查导出的 SFT 教师回复和偏好对双方。检查项包括损坏的转义、泄露的提示词占位文字、写给教师的内部指令，以及部分 Macro/Micro F1 练习中提示直接回答聚合步骤的问题。规则只覆盖已知模式。使用 `--decisions` 可附加按数据行内容哈希索引的复核记录，每项须含 `scenario_id` 和 `reason`。复核排除只适用于相同内容。程序将结果放入同级 `reviewed_*` 目录，原始输出不变，`metadata/exclusions.jsonl` 记录排除原因。对 v13 已存结果可直接执行以下命令，无需联网或 API Key。

```bash
python3 -m edu_synth.review runs/pilot-v13-replay/pilot_dataset --decisions runs/pilot-v13-replay/review_decisions.json
python3 -m edu_synth.review runs/pilot-v13-new/pilot_dataset --decisions runs/pilot-v13-new/review_decisions.json
```

## 来源与提交

- 主教材 [Dive into Deep Learning 固定版本](https://github.com/d2l-ai/d2l-en/tree/23d7a5aecceee57d1292c56e90cce307f183bb0a) 的文本采用 CC BY-SA 4.0，代码另有许可。完整署名、章节、版本和许可链接见 `config/sources.json` 和知识单元元数据。
- `sources/` 的两份项目补充材料用于经典文本表示和评估。模型生成的常见误解、学习目标和掌握标准由项目单独标注。
- 打包提交时优先提交代码、Prompt、配置、测试和必要的统计。若要公开附带生成数据、缓存或原文片段，先核对对应来源的许可、署名和公开范围。默认忽略 `runs/`、`.env` 和临时文件。
- 报告的 Q1（1）应分别解释 NaturalThoughts 和 Matrix 的原始框架。Q1（2）再说明这里使用和改编的方法、实际通过率和数据产量。

### 独立 SFT 和严格偏好筛选

使用 `--sft-only` 时学生只看到 response。出题与提示使用独立的 student_exercise 提示，在 private_solution 保存必填的内部解答。程序检查常见教师指令、部分数值等式及特定维度错误。scene_seed 只改变场景抽样，知识分组仍使用 seed。

在 `python3 -m edu_synth.preference` 上启用 `--strict`。该模式只运行 C 组。正例通过教学检查与独立单答事实核查后进入 screened/sft。Flash 重写时锁定带提示标记的题干，按短提示实际长度控制冗余，归一化字符数之比至少为 0.4。两次换序均选正例且负例事实通过时，另做单答核查与匿名复审。缺陷标签分歧时需复审确认目标缺陷。所有判断由同一 Plus 模型的不同请求完成，仍需抽查。未开启严格模式的旧实验可作对照。使用新目录运行，沿用同一预算账本。试跑配置见 config/pilot18.json。

### 可复算教学样本试跑

以下命令复用已有的知识单元。省略账本和预算参数时只生成离线 SFT 与未评审候选。第二条命令用于完成盲审的运行。请选用全新目录。

```bash
python3 -m edu_synth.structured --knowledge runs/live/knowledge_units.jsonl --run-dir runs/structured-check --seed 2301 --ledger-file runs/live/api.sqlite --budget 10
python3 -m edu_synth.structured_review runs/structured-check
```

输出目录内 sft 为监督候选，records.jsonl 保存题设、解题步骤、来源及评审。C/preference 是双向评审通过的数据，reviewed/preference 另经过模板一致性检查和跨划分去重。当前使用固定的六个知识点名称。[查看试跑报告](docs/structured-pilot.md)。

### 25 个题型的扩展试跑

[知识单元分类表](docs/topic-routes.md)对应 config/topic_routes.json。当前运行需要已完成的 120 个知识单元和已有的人民币账本。命令中的 10 是示例累计上限。首条命令调用 API，第二条只在本地复算、去重和导出。重复执行首条命令时会复用同目录已完成的记录，改动生成配置后使用新目录。

```bash
python3 -m edu_synth.extension --knowledge runs/live/knowledge_units.jsonl --run-dir runs/extension-v24 --seed 2401 --ledger-file runs/live/api.sqlite --budget 10
python3 -m edu_synth.extension_review runs/extension-v24 --knowledge runs/live/knowledge_units.jsonl
```

Flash 只改写请求句。Plus 核对意图、知识和指令遵循，再交换候选顺序评审两次。每个场景的题目、答案、学生证据和两份教师回复由模板锁定。学习评价分正确和有误两类，难度调整根据本轮模拟作答增加推导与纠错要求，或简化为带提示的第一步。当前没有长期学习记录。原始材料和票据在 records.jsonl，字段映射、候选数据与筛选决定在 reviewed 下。复核后可用第二条命令的 --exclusions 参数传入以场景 ID 为键、以排除原因为值的 JSON 对象。

复现第二版时用新目录，并在生成命令中增加 `--controlled`。例如使用 `--run-dir runs/extension-v25 --controlled`，再对该目录执行 extension_review。两版共用场景，禁止把结果叠加。旧版 F1 请求首次运行遇到数字校验误拒，当前代码允许知识点名称自带的数字。详情见[扩展试跑报告](docs/extension-pilot.md)。

### 教师改写、难度评审与长度对照

本地已有知识文件和百炼累计账本时，按以下顺序运行。第一条只复评 v25 的难度样本，未保存过该批数据可略过。其余步骤使用新参数，v26 和 v27 属于同一批，不能合并。10 表示累计预算示例。

```bash
python3 -m edu_synth.workload_replay runs/extension-v25 runs/workload-v26 --ledger-file runs/live/api.sqlite --budget 10
python3 -m edu_synth.teacher --knowledge runs/live/knowledge_units.jsonl --run-dir runs/teacher-v26 --ledger-file runs/live/api.sqlite --budget 10
python3 -m edu_synth.teacher_review runs/teacher-v26 --knowledge runs/live/knowledge_units.jsonl
python3 -m edu_synth.teacher_recovery runs/teacher-v26 runs/teacher-v27 --knowledge runs/live/knowledge_units.jsonl --ledger-file runs/live/api.sqlite --budget 10
python3 -m edu_synth.teacher_review runs/teacher-v27 --knowledge runs/live/knowledge_units.jsonl
python3 -m edu_synth.length_control runs/teacher-v27 --ledger-file runs/live/api.sqlite --budget 10
```

复核排除清单是以场景 ID 为键、剔除理由为值的 JSON。本轮在最后一次 teacher_review 时额外使用 `--exclusions runs/teacher-v27/exclusions.json`，换一批数据应重新复核。length_control 只读已筛选的训练集并输出两套互斥的训练候选，验证和测试仍用 reviewed 目录。选择 full 或 balanced 其一，不要合并。详细限制见[教师改写报告](docs/teacher-pilot.md)。

执行 `python3 -m edu_synth.assemble runs/teacher-v27` 将 full 训练候选和原验证、测试划分汇总到 pilot 目录。该命令校验所有偏好对与 SFT 的共同输入及优选答复一致，并检查分组和重复回复。该目录只用于试跑分析。
