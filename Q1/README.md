# Q1 · 中文 NLP 教学数据合成

根据教材中的知识点生成教学场景，构建监督微调（SFT）对话和偏好对。目标任务包括讲解、出题、提示、诊断、反馈、评价和难度调整。

## 代码导读

1. [教材处理](edu_synth/corpus.py)依据[来源清单](config/sources.json)切分文本，记录出处与许可。[知识单元表](docs/topic-routes.md)列出知识点、教学用途和数据划分。
2. [场景合成](edu_synth/release.py)和[教学案例生成](edu_synth/release_cases.py)构造学生请求与教师回复。模型输入见[提示词模板](prompts/)和[系统提示词目录](docs/prompt-catalog.md)。
3. [偏好对构造](edu_synth/release_contrast.py)生成对照回复，[事实核查](edu_synth/release_fact.py)检查回答中的知识性问题。
4. [筛选与导出](edu_synth/release_select.py)写出训练集、验证集和测试集。[校验脚本](edu_synth/release_verify.py)检查导出结果。[数据说明](docs/dataset.md)列出了样本数量、字段、适用范围和教材署名。

## 离线演示

在 Q1 目录下使用 Python 3.9 或更高版本运行。

```bash
python3 -m unittest discover -s tests
python3 -m edu_synth demo --scenes 80 --run-dir runs/demo
```

演示使用固定样例，输出到 `runs/demo/fixture_dataset/`，仅用于检查处理流程。正式合成需要教材、模型服务和相应的 API 密钥，调用可能产生费用。筛选依赖见 [requirements-release.txt](requirements-release.txt)。

## 训练数据

正式筛选默认将数据写入 `dataset/`。其中 `sft/` 保存完整对话，`preference/` 保存相同上下文下的优选和对照回复，`metadata/` 保存逐行对应的来源及评审信息。训练时按 [Q2 的目录结构](../Q2/)读取。
