# Weasel Control Hub（小狼毫输入法中枢）

一款面向 Windows **Rime 小狼毫（Weasel）+ 雾凇拼音（rime-ice）** 的高颜值、零卡顿、独立开箱即用可视化控制中枢，采用「素玄 · 国潮鎏金」设计语言，关闭即释放全部资源、平时打字零性能干扰。

<p align="center">
  <img src="assets/xuanjin_preview_night.png" width="320" alt="玄 · 深色模式" />
  &nbsp;&nbsp;
  <img src="assets/xuanjin_preview_day.png" width="320" alt="素 · 浅色模式" />
</p>

## 核心特性

- **候选框皮肤与样式**：一键切换 `跟随系统 / 素 / 玄` 主题，内置同源国潮候选框皮肤（`素玄·鎏金 / 素玄·朱砂 / 素玄·浓墨`），实时调节横/竖排、每页词数（5/7/9）、字体、字号、透明度与圆角。
- **输入行为与状态（语义直白 + 防错位）**：
  - 直观切换 `标点符号（中 / 英）`、`字形输出（简 / 繁）`、`字符形态（半角 / 全角）`、`拼音显示（内嵌 / 浮窗）`、`候选 Emoji 表情（开 / 关）`，支持雾凇全拼及小鹤/自然码/微软/搜狗双拼。
  - **动态解析 `<schema>.schema.yaml` 的 `switches` 索引**，彻底杜绝硬编码索引错位导致的假开关问题。
- **小狼毫快捷工具箱**：集成窗口置顶、26 键触摸键盘、快捷短语编辑、用户词典管理、资料同步、重启算法服务与一键打开配置目录。
- **极致性能与零后台残留**：
  - 高 DPI 底图缓存（单帧绘制 `< 0.2ms`）+ 60fps 阻尼惯性平滑滚轮。
  - 400ms 防抖后台异步部署，拖动滑块与连续点击零卡顿。
  - **不挂全局钩子、不常驻后台**：平时打字零干扰；点击右上角 `×` 彻底退出进程（0% CPU、0 MB 内存），所有已生效配置保留在小狼毫原生 `.yaml` 中。

## 快速开始

### 1. 环境要求
- Windows 10 / 11
- Python 3.10+
- 已安装 [Rime 小狼毫（Weasel）](https://github.com/rime/weasel)（推荐搭配 [雾凇拼音 rime-ice](https://github.com/iDvel/rime-ice)）

### 2. 安装依赖并启动
```bash
git clone https://github.com/zhangqi423820-ai/weasel-control-hub.git
cd weasel-control-hub
pip install -r requirements.txt
python rime_hub.py
```

也可以直接双击项目内的 `launch_hub.vbs` 无黑框静默启动。

### 3. 路径自动识别与环境变量（可选）
程序默认自动识别 Windows 注册表与 `%APPDATA%\Rime` 及小狼毫安装目录；如需自定义路径，可设置环境变量：
- `RIME_USER_DIR`：指定自定义 Rime 用户配置目录
- `AGY_LAUNCHER_CONFIG`：可选，指向启动台 `launcher_config.json` 以联动日夜主题与界面字体

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
