"""Stable look statuses for the panel and Chinese messages for chat tools."""

from enum import StrEnum

LOOK_WINDOW_SECONDS = 25
VISION_NOTICE = "截图会交给你在猫娘计划中配置的视觉模型。若使用第三方云服务，图片会发送到该服务。"


class LookStatus(StrEnum):
    WINDOW = "window"
    MOUSE_BUSY = "mouse_busy"
    WINDOWS_REQUIRED = "windows_required"
    LAUNCHER = "launcher"
    SMALL_WINDOW = "small_window"
    DARK_FRAME = "dark_frame"
    CAPTURE_ERROR = "capture_error"
    DELIVERY_ERROR = "delivery_error"
    PROCESSING_ERROR = "processing_error"
    SENT = "sent"


LOOK_TEXT = {
    LookStatus.WINDOW: f"请在发出请求后 {LOOK_WINDOW_SECONDS} 秒内切回金铲铲窗口。",
    LookStatus.MOUSE_BUSY: "等你松开鼠标后继续看图。",
    LookStatus.WINDOWS_REQUIRED: "棋盘截图需要在 Windows 上运行猫娘计划。",
    LookStatus.LAUNCHER: "已识别金铲铲启动器，进入棋盘后继续看图。",
    LookStatus.SMALL_WINDOW: "游戏窗口太小，放大后再试一次。",
    LookStatus.DARK_FRAME: "当前画面是黑屏或单色，请等棋盘出现后再试。",
    LookStatus.CAPTURE_ERROR: "当前窗口无法截图，可以切到无边框或窗口模式后再试。",
    LookStatus.DELIVERY_ERROR: "猫娘计划暂时接收不到这张图，可以再喊我试一次。",
    LookStatus.PROCESSING_ERROR: "猫娘计划暂时处理不了游戏截图，可以再喊我试一次。",
    LookStatus.SENT: "画面已提交，回复见 {role} 的聊天。",
}
LOOK_FAILED = "这次没有拿到画面。"
