"""Device SDK targets. Generator API versions are a separate choice."""
from dataclasses import dataclass


@dataclass(frozen=True)
class LvglTarget:
    release: str
    wasm_preview: bool
    max_generator_api: int

    @property
    def major(self) -> str:
        return self.release.split(".")[0]


TARGETS = {
    target.release: target for target in (
        LvglTarget("8.4.0", wasm_preview=False, max_generator_api=2),
        LvglTarget("9.5.0", wasm_preview=True, max_generator_api=4),
    )
}
DEFAULT_RELEASE = "9.5.0"


def unsupported_widget_setting(major: str, widget: dict) -> tuple[str, str] | None:
    if major == "8":
        if widget.get("type") == "scale":
            return "type", "LVGL 8 没有 scale 控件；可改用 meter，或选择 LVGL 9"
        if widget.get("type") == "image" and widget.get("image_align") == "stretch":
            return "image_align", "LVGL 8 图片不支持非等比拉伸；可选择 contain、cover 或 center"
    return None


def project_target(project: dict) -> LvglTarget:
    if project.get("lvgl8_gif_mode", "animate") not in ("animate", "first_frame"):
        raise ValueError("lvgl8_gif_mode 必须是 animate 或 first_frame")
    major = project.get("lvgl_version")
    if "lvgl_release" in project:
        release = project["lvgl_release"]
        target = TARGETS.get(release) if isinstance(release, str) else None
        if target is None or ("lvgl_version" in project and target.major != str(major)):
            raise ValueError(f"LVGL 目标版本无效：lvgl_version={major}, lvgl_release={release}")
        return target
    if "lvgl_version" not in project:
        return TARGETS[DEFAULT_RELEASE]
    for target in reversed(TARGETS.values()):
        if target.major == str(major):
            return target
    raise ValueError(f"不支持 LVGL {major}")
