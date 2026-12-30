"""一次性扫码授权助手：打开可见 Chrome 窗口供用户扫码登录抖音创作者中心、小红书创作平台与 AiToEarn，
会话保存在 ~/.config/storyvision/creator_browser_profile，供 StoryVision『存草稿（绝不自动发布）』调用。"""

from __future__ import annotations

from pathlib import Path
from playwright.sync_api import sync_playwright

PROFILE_DIR = Path.home() / ".config" / "storyvision" / "creator_browser_profile"


def main() -> None:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"正在打开创作者授权浏览器（会话目录: {PROFILE_DIR}）...")
    print("请在打开的标签页中分别扫码登录：1.抖音创作者中心 2.小红书创作平台 3.AiToEarn，完成后关闭浏览器窗口即可。")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            executable_path="/usr/bin/google-chrome" if Path("/usr/bin/google-chrome").is_file() else None,
        )
        p1 = ctx.pages[0] if ctx.pages else ctx.new_page()
        p1.goto("https://creator.douyin.com/creator-micro/home")
        p2 = ctx.new_page()
        p2.goto("https://creator.xiaohongshu.com/publish/publish")
        p3 = ctx.new_page()
        p3.goto("https://aitoearn.cn/")
        try:
            p1.wait_for_event("close", timeout=600_000)
        except Exception:
            pass
        ctx.close()
    print("创作者会话已保存，现在可在 StoryVision 工作台一键投递抖音/小红书草稿箱。")


if __name__ == "__main__":
    main()
