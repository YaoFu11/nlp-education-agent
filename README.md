# 面向大学生的 NLP 个性化学习助手

项目分为三部分。Q1 从教材构建中文教学对话和偏好对，Q2 用这些数据微调 Qwen2.5-0.5B，Q3 结合教材检索和学生学习记录开展多轮辅导。

| 题目 | 核心代码 | 配套材料 |
| --- | --- | --- |
| [Q1 教学数据合成](Q1/) | [场景生成](Q1/edu_synth/release.py) · [偏好对构造](Q1/edu_synth/release_contrast.py) · [筛选与导出](Q1/edu_synth/release_select.py) · [数据校验](Q1/edu_synth/release_verify.py) | [数据格式](Q1/docs/dataset.md) · [提示词](Q1/prompts/) · [测试](Q1/tests/) |
| [Q2 模型微调与评估](Q2/) | [LoRA 训练与 DPO 优化](Q2/finetuning/train.py) · [模型评估](Q2/finetuning/evaluate.py) · [结果绘图](Q2/finetuning/plot.py) | [依赖](Q2/requirements-training.txt) · [结果校验](Q2/finetuning/check.py) |
| [Q3 个性化教学智能体](Q3/) | [对话与学习记忆](Q3/tutor.py) · [模型调用](Q3/models.py) · [出题与批改](Q3/exercises.py) · [对照实验](Q3/experiment.py) | [教学案例](Q3/cases.json) · [提示词](Q3/prompts/) · [测试](Q3/test_tutor.py) |

## 离线测试

在仓库根目录运行以下命令，无需模型权重或 API 密钥。

```bash
(cd Q1 && python3 -m unittest discover -s tests)
(cd Q3 && python3 -m unittest)
```

各题目录中的 README 说明了运行步骤。完整训练需要另行准备 Q1 导出的数据集，本地教学模式需要 Q2 训练得到的适配器。
