# NLP Education Agent

A Chinese-language NLP tutor for university students.

| Part | Contents | Status |
| --- | --- | --- |
| [Q1](Q1/) | Data synthesis, preference construction and verification | Implemented |
| [Q2](Q2/) | Supervised fine-tuning and preference training | Implemented |
| Q3 | Personalized agent and memory | Planned |

## Q1

Run from the repository root with Python 3.9 or later.

```bash
cd Q1
python3 -m unittest discover -s tests -v
python3 -m edu_synth demo --scenes 80 --run-dir runs/demo
```

The demo is offline and uses fixtures. Live generation requires a separate API key and incurs charges. Credentials, runtime logs, training data and checkpoints are excluded.

See the [generation procedure](Q1/docs/formal-release.md) and [prompt catalog](Q1/docs/prompt-catalog.md).
