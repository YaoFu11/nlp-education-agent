# 大学生 NLP 中文教学数据

| 划分 | SFT 条数 | 偏好对数 | 知识单元 |
| --- | ---: | ---: | ---: |
| train | 1000 | 500 | 95 |
| validation | 125 | 62 | 13 |
| test | 125 | 63 | 12 |

仅使用 train 拟合模型。用 validation 调参，保留 test 做最终评估。两类训练数据各有 40% 为多轮。偏好数据复用同一划分中部分 SFT 的学生对话和优选回复，每对增加一条较差回复。训练集共有 1000 个独立对话上下文。

## 读取方式

每个 JSONL 文件每行一个 UTF-8 对象。sft 下的 messages 为完整对话。历史回复用于提供上下文，建议只对最后一条 assistant 回复计算监督损失。preference 下的 prompt 是历史对话，chosen 和 rejected 分别是仅含一条 assistant 消息的数组。分别与 prompt 拼接后套用一次聊天模板，避免重复拼接历史。用 Qwen2.5-0.5B 原始聊天模板核算，最长序列 568 tokens，设置 1024 可覆盖全部样本。

metadata 下同名文件按行对齐，row 从 0 开始。id 连接两类数据，unit_id 连接 sources.jsonl。level 是预设教学难度。review 保存两次调换顺序的评审，side 表示该轮优选回复所在位置。评审、缺陷标签与来源仅供分析，不能作为模型输入。summary.json 中 near 统计两条回复的 token 差除以较长回复长度不超过 20% 的对数。verification.json 提供检查结果和文件哈希。

## 适用范围与限制

覆盖讲解、出题、提示、诊断、反馈、评价及难度调整。所有学生表现均为合成场景。两次评审使用同一模型，仍可能存在共同盲点。部分请求和负例带有固定句式，不能用本数据单独证明真实学生的学习增益。组间隔离与文本相似度检查无法排除所有概念重叠。

## 来源与改编

参考 Aston Zhang、Zachary C. Lipton、Mu Li、Alexander J. Smola 的 Dive into Deep Learning 英文版以及本项目编写的两篇基础材料。对原知识点进行了中文改写、情景设计、练习与对照回答合成。sources.jsonl 逐项记录作者、版本、原文链接、行范围、哈希与许可。项目材料附在 sources 目录，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 提供。D2L 教材文字及相应改编内容遵循 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)，教材代码许可见对应的 code_license_url。
