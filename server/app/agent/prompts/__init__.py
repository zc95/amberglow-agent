"""集中加载随代码发布的固定提示词。"""

from pathlib import Path

# 从当前包定位模板，与服务的启动目录无关。随模块导入读取一次，不在每轮对话中读文件。
_PROMPTS = Path(__file__).parent
SYSTEM_PROMPT = (_PROMPTS / "system.md").read_text(encoding="utf-8").strip()
MEMORY_PROMPT = (_PROMPTS / "memory.md").read_text(encoding="utf-8").strip()
FINAL_PROMPT = (_PROMPTS / "final.md").read_text(encoding="utf-8").strip()
PLAN_PROMPT = (_PROMPTS / "plan.md").read_text(encoding="utf-8").strip()
