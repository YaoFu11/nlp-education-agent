# Q1（2）正式合成与验收

以已分组的 120 个知识单元为输入。小批次与旧试跑仅用于检查规则。正式主批次 2185 个候选包含教材场景与程序生成的计算题。1619 个候选通过调换位置后的两次正例审查并进入额外事实核查。另生成 840 个结构化案例候选，独立检查题目与该任务实际需要的字段。生成使用 qwen3.7-flash，审查使用 qwen3.7-plus。

每个场景可以有初始负例和另行生成的负例。仅保留两次顺序相反的评审均认可优选方向、事实与目标缺陷的有效对。先过滤明显答案泄漏、无图引用、格式异常等，再用整数规划联合选择 SFT 与偏好对。每个入选的偏好对必须匹配入选的 SFT，单场景最多一对。目标函数优先缩小回复长度差，约束任务覆盖、多轮比例、各知识单元数量与长度偏向。诊断类长度相近的负例较少，训练集每类偏好对下限设为 30，SFT 下限 95。偏好训练集有 242 对优选较长，240 对较短，18 对等长。

本轮账本估算新增 27.9896284 元，含先前试跑累计 33.709949 元。累计中有 1.0926648 元为网络异常请求的预留，按预留计入上限。账本使用配置单价与返回用量，实际金额以百炼账单为准。

## 本地筛选与复核

在项目根目录使用安装 requirements-release.txt 的 Python 环境。分词器和 tokenizer_config.json 来自 Qwen/Qwen2.5-0.5B，版本见 dataset/verification.json。默认读取本地 Hugging Face 缓存，也可给两条命令添加 --tokenizer 指向 tokenizer.json。筛选需要保留 runs 下的候选和评审记录，第二条验收命令只需要成品数据、项目代码和分词器。

```bash
python3 -m edu_synth.release_select
python3 -m edu_synth.release_verify
```

验收检查划分、角色顺序、数量、双向投票、偏好与监督样本的一致性及模板长度。对完整对话和优选回复合并后的文本归一化数字，以字符三元组 Jaccard 相似度达到 0.80 判定近重复。该方法不能识别所有语义改写。

## 生成命令记录

下列命令使用已配置的北京百炼环境和同一账本，会产生 API 费用。原始记录保留在本机。模型服务变化和采样随机性会影响重新生成的结果。

```bash
python3 -m edu_synth.release --knowledge runs/live/knowledge_units.jsonl --root runs/formal-02 --ledger runs/live/api.sqlite --budget 100 --workers 44 --rounds 18
python3 -m edu_synth.release_fact --root runs/formal-02 --ledger runs/live/api.sqlite --budget 100 --until 2185
python3 -m edu_synth.release_cases --knowledge runs/live/knowledge_units.jsonl --root runs/formal-cases --ledger runs/live/api.sqlite --budget 100 --workers 36
python3 -m edu_synth.release_contrast runs/formal-02 runs/formal-cases runs/formal-contrast --ledger runs/live/api.sqlite --budget 100 --workers 42
```
