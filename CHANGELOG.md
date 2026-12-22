# Changelog

## 2026-12-22

### Fixed
- **软键盘显存泄漏与截屏卡顿根治（ime_kb_web.py）**：在初始化 QtWebEngine 前默认注入 QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-gpu-compositing"，禁用透明无边框网页窗口在 Windows + NVIDIA 显卡环境下的 D3D11/GPU 合成通道。
  - 修复前：软键盘收起驻留后台时，WDDM 进程专用显存提交配额以约 500 MB/分钟持续增长（15 分钟可达 7.5 GB+），并加剧高刷屏下桌面窗口管理器（DWM）与截屏工具（如 QQ 截图）的合成冲突。
  - 修复后：实测专用显存配额稳定在约 16 MB 零增长，软键盘外观、机械轴音效与交互手感保持不变。