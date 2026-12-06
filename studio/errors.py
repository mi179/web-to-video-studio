"""引擎异常体系（仅依赖标准库）。

CLI 统一捕获 ``StudioError``：打印「[错误] 精确定位 + [建议] 修复提示」，绝不吐裸堆栈。
"""

from __future__ import annotations


class StudioError(Exception):
    """引擎可预期错误基类。"""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class StoryboardError(StudioError):
    """分镜剧本 JSON 格式或协议校验错误。"""


class TTSError(StudioError):
    """阶段 1：TTS 语音合成 / 缓存错误。"""


class ComposeError(StudioError):
    """阶段 3：字幕渲染或 FFmpeg 合成错误。"""


class GateError(StudioError):
    """成片门禁（verify_output）未通过。"""

    def __init__(self, message: str, hint: str | None = None, problems: list[str] | None = None) -> None:
        super().__init__(message, hint)
        self.problems = list(problems or [])


class ActionError(StudioError):
    """阶段 2：网页演播动作错误，携带 scene.id / 动作序号 / 选择器的精确定位。"""

    def __init__(
        self,
        reason: str,
        *,
        scene_id: str | None = None,
        action_index: int | None = None,
        action_type: str | None = None,
        selector: str | None = None,
        hint: str | None = None,
    ) -> None:
        self.reason = reason
        self.scene_id = scene_id
        self.action_index = action_index  # 0 基；展示时 +1
        self.action_type = action_type
        self.selector = selector
        parts: list[str] = []
        if scene_id is not None:
            parts.append(f"scene.id=`{scene_id}`")
        if action_index is not None:
            parts.append(f"第 {action_index + 1} 个动作")
        if action_type:
            parts.append(f"({action_type})")
        if selector:
            parts.append(f"选择器 `{selector}`")
        prefix = " / ".join(parts)
        super().__init__(f"{prefix}: {reason}" if prefix else reason, hint)

    def locate(self) -> dict[str, object]:
        return {
            "scene_id": self.scene_id,
            "action_index": None if self.action_index is None else self.action_index + 1,
            "action_type": self.action_type,
            "selector": self.selector,
            "reason": self.reason,
            "hint": self.hint,
        }
