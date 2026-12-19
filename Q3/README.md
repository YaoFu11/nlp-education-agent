# Q3 · NLP 个性化教学助手

从 Q3 目录运行，保留同级 Q1 的代码和配置。模型二选一，默认本地。Python 3.13 下已测试。

- 本地模式依赖 Q2 的 requirements-training.txt、本机缓存的 Qwen/Qwen2.5-0.5B 和已训练的适配器。适配器相对于 Q3 的路径为 ../../nlp-education-synthesis/runs/full/dpo/。仓库不含模型权重，请将 Q2 训练得到的 dpo 适配器放到该路径。
- 百炼模式使用标准库和 Q1 账本模块。设置环境变量 DASHSCOPE_API_KEY，使用北京兼容接口。会向服务商发送学生输入、局部历史、画像与相关材料。只用合成数据。runs/billing.sqlite 按配置估算，单账本上限 5 元，新目录不继承原账本。相同请求可命中缓存。
- 进入会话后可输入 /profile 我是初学者，喜欢先看例子、/memory、/new、/forget 或 /quit，各命令单独输入。/new 结束未答题并清除短期历史，长期记录保留。/forget 删除当前学生在 learners 和 events 的记录，不清除独立 API 缓存、服务商记录或导出的实验文件。学生编号不等同于身份认证，请勿部署为公开服务。

~~~bash
python tutor.py --student demo --mode local
python tutor.py --student demo --mode api
~~~

建议依次输入“出一道TF-IDF基础题”“TF=20, DF=5”“/new”“再考我一次”“/memory”。只批改当前题。数字按顺序用逗号分隔，支持常用分数、百分数、简单汉字整数或 TF、DF 具名答案。普通文字未必能可靠识别。支持 TF-IDF、二元组、精确率、召回率、F1、缩放点积注意力。其余主题仅提供有限教材检索。

~~~bash
python -m unittest -v
python experiment.py local
python experiment.py api
python verify.py
~~~

experiment.py 每次重建同名合成学生的实验记录，和交互数据库分开。verify.py 需要先完成上述两个后端的实验，仓库不含运行轨迹。调试轨迹含标准答案及内部状态，不能呈现给作答中的学生。复跑模型时，措辞、角色选择可能变化。

knowledge.jsonl 由 Q1 提取，保留来源、原文行号、摘要哈希和许可。114 个 D2L 教材片段来自 Aston Zhang、Zachary C. Lipton、Mu Li 和 Alexander J. Smola 的 Dive into Deep Learning，文本及相应改编遵循 CC BY-SA 4.0，代码见每条来源的 LICENSE-SAMPLECODE 链接。其余 6 个来自 Q1 自编材料，CC BY 4.0。
