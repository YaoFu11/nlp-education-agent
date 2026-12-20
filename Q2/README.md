# Q2 · 模型微调与评估

[训练脚本](finetuning/train.py)以 Qwen2.5-0.5B 为基座，先用 LoRA 进行监督微调（SFT），再从 SFT 适配器继续进行直接偏好优化（DPO）。训练集包含 1,000 条教学对话和 500 对偏好样本。验证集用于选择检查点，测试集用于最终评估。

## 数据与环境

在 Q2 目录下运行。将 [Q1 导出的数据集](../Q1/docs/dataset.md)放在 `Q2/dataset/`。以下四个目录均需包含 `train.jsonl`、`validation.jsonl` 和 `test.jsonl`，每个数据文件与对应的元数据文件按行对齐。

- `dataset/sft/`
- `dataset/preference/`
- `dataset/metadata/sft/`
- `dataset/metadata/preference/`

脚本优先使用 Apple MPS，其他环境使用 CPU。首次加载基座模型需要本地缓存或联网下载。

```bash
python3 -m pip install -r requirements-training.txt
python3 finetuning/train.py --stage both
python3 finetuning/evaluate.py
python3 finetuning/plot.py
python3 finetuning/check.py
```

训练产物保存在 `runs/full/`，其中 `sft/` 和 `dpo/` 分别保存两个阶段选出的适配器。[评估脚本](finetuning/evaluate.py)将指标和回答样例写入 `results/full/`。[绘图脚本](finetuning/plot.py)生成实验图表，[校验脚本](finetuning/check.py)检查数据划分、模型参数和评估结果。
