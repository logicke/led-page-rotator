# LED 全屏网页轮换器（Web Page Rotator）

基于 Python 与 `tkinter` 的 Windows 桌面工具，用于将多个网页按设定时间间隔在 Google Chrome 中自动轮换展示，支持全屏模式（`F11`）、全局热键控制、延时启动、打开界面自动启动、开机自启以及基于 `config.json` 与同目录图标的自定义配置。

---

## 核心特性

* **自动标签页轮换与全屏展示**：支持在新建或已有 Chrome 窗口中打开多组 URL，按指定秒数循环切换，支持自动最大化与模拟 `F11` 全屏。
* **全局热键控制**：基于 Windows 低级键盘钩子（`WH_KEYBOARD_LL`）实现暂停/继续（默认 `Space`）与退出（默认 `Ctrl+Q`），支持自定义热键与恢复默认；主界面输入框聚焦时自动避让输入，避免误触发。
* **屏幕正中提示浮窗（ToastOverlay）**：在屏幕正中显示自动隐藏的置顶提示条，暂停/恢复状态提示默认 3 秒后自动消失，延时启动期间实时显示倒计时。
* **灵活的启动控制**：支持延时启动（默认 `30` 秒，支持启用开关与自定义秒数）、打开界面自动启动轮换，以及当前用户注册表开机自启（仅在状态变化时更新注册表，减少重复弹窗）。
* **外部配置与图标自动加载**：所有参数持久化保存在同目录 `config.json` 中；支持自定义窗体标题、页面标题、网址框说明文字与图标文件，程序启动时自动查找指定图标或同目录首个 `.ico` 文件并应用。
* **滚动日志记录**：自动生成 `led_rotator.log` 运行日志，按大小滚动归档（单个最大 `2MB`，保留最近 `3` 个备份）。

---

## 目录结构与部署方式

建议将程序文件、配置文件与图标放在同一目录中（例如 `D:\LED轮换器\`）：

* `led.exe`（或 Python 源码脚本）
* `config.json`（配置文件，首次运行若不存在会自动按默认配置生成）
* `icon.ico`（图标文件，放在程序同目录后自动显示于主窗体与提示弹窗）
* `led_rotator.log`（运行日志文件，程序运行时自动生成）

> **打包部署提示**：使用 PyInstaller 打包生成 `led.exe` 后，复制到其他电脑使用时，建议一并将已配置好的 `config.json` 与 `icon.ico` 复制到 `led.exe` 同级目录。

---

## 配置文件说明（`config.json`）

首次运行后会在程序所在目录生成 `config.json`，可直接编辑以下字段：

| 字段名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `window_title` | `string` | `"十堰市中心血站LED全屏轮换器"` | 程序主窗体标题 |
| `page_title` | `string` | `"十堰市中心血站LED全屏轮换器"` | 页面最上方主标题 |
| `urls_label` | `string` | `"网页URL（每行一个）:"` | 网址输入框上方提示文案 |
| `icon_file` | `string` | `"icon.ico"` | 图标文件名或路径（未命中时自动检索同目录首个 `.ico`） |
| `urls` | `array<string>` | `[]` | 待轮换的网页 URL 列表 |
| `interval` | `int` | `5` | 网页轮换间隔时间（秒，须大于 `0`） |
| `open_mode` | `string` | `"new"` | 打开模式：`"new"`（新建 Chrome 窗口）或 `"existing"`（已有 Chrome 窗口） |
| `fullscreen` | `boolean` | `true` | 是否启用全屏模式（发送 `F11`） |
| `auto_start_on_open` | `boolean` | `false` | 打开程序界面时是否自动启动轮换与全屏 |
| `hotkey_enabled` | `boolean` | `true` | 是否启用热键控制 |
| `pause_hotkey` | `string` | `"space"` | 暂停/继续热键表达式 |
| `quit_hotkey` | `string` | `"ctrl+q"` | 退出热键表达式 |
| `startup_enabled` | `boolean` | `false` | 是否写入当前用户开机启动项（`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`） |
| `startup_delay_enabled` | `boolean` | `false` | 是否启用延时启动 |
| `startup_delay` | `int` | `30` | 延时启动等待秒数（默认 `30` 秒） |

---

## 使用说明

1. **填写网址与时间**：在“网页URL”文本框中输入目标网址（每行一个），设置“轮换时间（秒）”。
2. **配置启动与全屏方式**：按需勾选“启用延时启动”并调整秒数，选择 Chrome 打开模式，勾选“启用全屏模式 (F11)”、“打开程序界面自动启动轮换”或“开机自动启动网页轮换器”。
3. **配置热键**：设置“暂停/继续热键”与“退出热键”，点击“应用热键”生效，或点击“恢复默认”。
4. **保存与运行**：点击“保存配置”写入 `config.json`，或直接点击“▶ 开始”保存配置并启动轮换；运行中可通过热键暂停/恢复或退出，也可点击“■ 停止”结束轮换。

---

## 开发与打包参考

### 依赖库

```bash
pip install pyautogui pygetwindow pillow pyinstaller
```

### 打包示例

```bash
pyinstaller -F -w --icon=icon.ico led.py
```

打包完成后，将生成的 `led.exe` 与 `config.json`、`icon.ico` 放置在同一目录即可运行。